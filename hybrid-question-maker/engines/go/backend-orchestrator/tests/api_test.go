package tests

import (
	"bytes"
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/config"
)

func helperEnv(t *testing.T, mode string, env map[string]string, mod func(*config.Config)) *env {
	return newEnv(t, helperRegistry(t, mode, env, 20000, 2), mod)
}

func TestHealthEnvelopesAndHeaders(t *testing.T) {
	e := helperEnv(t, "ok", nil, nil)
	r := e.get("/api/v1/health", "")
	if r.Status != 200 || r.Body["ok"] != true || r.data()["status"] != "ok" || r.data()["service"] != "hybrid-question-maker" || r.data()["api_version"] != "v1" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	for _, k := range []string{"version", "time"} {
		if r.data()[k] == nil {
			t.Fatalf("missing %s", k)
		}
	}
	if r.Header.Get("X-API-Version") != "v1" || r.Header.Get("X-Content-Type-Options") != "nosniff" || r.Header.Get("Cache-Control") != "no-store" || r.Header.Get("X-Request-ID") == "" {
		t.Fatalf("%v", r.Header)
	}
	if rd := e.get("/api/v1/health/ready", ""); rd.Status != 200 || rd.data()["status"] != "ready" || rd.data()["checks"].(map[string]any)["database"] == nil {
		t.Fatalf("%d %s", rd.Status, rd.Raw)
	}
}

func TestErrorConventions(t *testing.T) {
	e := helperEnv(t, "ok", nil, nil)
	r := e.get("/nope", "")
	if r.Status != 404 || r.Body["ok"] != false || r.errCode() != "not_found" || r.Body["error"].(map[string]any)["request_id"] == "" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	if r = e.do("DELETE", "/api/v1/health", "", nil, nil); r.Status != 405 || r.errCode() != "method_not_allowed" || r.Header.Get("Allow") != "GET" {
		t.Fatalf("%d %s %v", r.Status, r.Raw, r.Header)
	}
	if e.get("/", "").Status != 404 {
		t.Fatal("no homepage expected")
	}
	// request id: a valid client id is echoed, an unsafe one is replaced
	r = e.do("GET", "/api/v1/health", "", nil, map[string]string{"X-Request-ID": "client-id-12345"})
	if r.Header.Get("X-Request-ID") != "client-id-12345" {
		t.Fatalf("%v", r.Header)
	}
	r = e.do("GET", "/api/v1/health", "", nil, map[string]string{"X-Request-ID": "has spaces and ! chars"})
	if id := r.Header.Get("X-Request-ID"); id == "" || strings.Contains(id, " ") {
		t.Fatalf("%q", id)
	}
}

func TestInternalPingSecret(t *testing.T) {
	e := helperEnv(t, "ok", nil, nil)
	if e.get("/api/v1/internal/ping", "").Status != 401 {
		t.Fatal("missing secret")
	}
	if r := e.do("GET", "/api/v1/internal/ping", "", nil, map[string]string{"X-Internal-Secret": "wrong"}); r.Status != 401 {
		t.Fatal("wrong secret")
	}
	if r := e.do("GET", "/api/v1/internal/ping", "", nil, map[string]string{"X-Internal-Secret": e.cfg.InternalSecret}); r.Status != 200 || r.data()["pong"] != true {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
}

func TestCORS(t *testing.T) {
	e := helperEnv(t, "ok", nil, nil)
	r := e.do("OPTIONS", "/api/v1/jobs", "", nil, map[string]string{"Origin": "https://app.example.test", "Access-Control-Request-Method": "POST"})
	if r.Status != 204 || r.Header.Get("Access-Control-Allow-Origin") != "https://app.example.test" || !strings.Contains(r.Header.Get("Access-Control-Allow-Headers"), "Authorization") {
		t.Fatalf("%d %v", r.Status, r.Header)
	}
	r = e.do("GET", "/api/v1/health", "", nil, map[string]string{"Origin": "https://evil.example"})
	if r.Header.Get("Access-Control-Allow-Origin") != "" {
		t.Fatal("foreign origin must not be allowed")
	}
	r = e.do("OPTIONS", "/api/v1/jobs", "", nil, map[string]string{"Origin": "https://evil.example"})
	if r.Header.Get("Access-Control-Allow-Origin") != "" {
		t.Fatal("foreign origin preflight must not be allowed")
	}
}

func TestAuthenticationAndAuthorization(t *testing.T) {
	e := helperEnv(t, "ok", nil, nil)
	for _, path := range []string{"/api/v1/engines", "/api/v1/jobs"} {
		if r := e.get(path, ""); r.Status != 401 || r.Header.Get("WWW-Authenticate") == "" {
			t.Fatalf("%s %d", path, r.Status)
		}
		if r := e.get(path, "wrong-key-0123456789abcdef"); r.Status != 401 {
			t.Fatalf("%s wrong key %d", path, r.Status)
		}
	}
	if r := e.do("GET", "/api/v1/engines", "", nil, map[string]string{"X-API-Key": keyAlice}); r.Status != 200 {
		t.Fatalf("X-API-Key: %d", r.Status)
	}
	// ownership: alice's job is invisible to everyone else (404, not 403); there is no admin role that can see other people's jobs
	r := e.postJSON("/api/v1/jobs", keyAlice, map[string]any{"engine": "helper-engine", "operation": "ping"})
	id := jobID(t, r)
	e.wait(id, keyAlice)
	if e.get("/api/v1/jobs/"+id, keyBob).Status != 404 || e.get("/api/v1/jobs/"+id, keyAdmin).Status != 404 || e.get("/api/v1/jobs/"+id, keyAlice).Status != 200 {
		t.Fatal("job isolation broken")
	}
	if e.postJSON("/api/v1/jobs/"+id+"/cancel", keyBob, nil).Status != 404 {
		t.Fatal("bob must not cancel alice's job")
	}
	if l := e.get("/api/v1/jobs", keyBob); l.Status != 200 || l.data()["count"].(float64) != 0 {
		t.Fatalf("%s", l.Raw)
	}
	if l := e.get("/api/v1/jobs", keyAdmin); l.data()["count"].(float64) != 0 { // no admin role: "root" sees only its own (none)
		t.Fatalf("%s", l.Raw)
	}
	if e.get("/api/v1/jobs/not-a-valid-id!", keyAlice).Status != 404 || e.get("/api/v1/jobs/job-doesnotexist00", keyAlice).Status != 404 {
		t.Fatal("unknown ids must be 404")
	}
}

func TestEngineDiscoveryHidesInternals(t *testing.T) {
	e := helperEnv(t, "ok", map[string]string{"SECRET_THING": "x"}, nil)
	r := e.get("/api/v1/engines?check=true", keyAlice)
	if r.Status != 200 {
		t.Fatalf("%s", r.Raw)
	}
	list := r.data()["engines"].([]any)
	eng := list[0].(map[string]any)
	if eng["name"] != "helper-engine" || eng["status"] != "ok" || eng["operations"] == nil {
		t.Fatalf("%+v", eng)
	}
	for _, banned := range []string{`"command"`, `"env"`, `"dir"`, `"path"`, "SECRET_THING", "HQM_TEST"} {
		if strings.Contains(string(r.Raw), banned) {
			t.Fatalf("response leaks %q", banned)
		}
	}
	if len(r.data()["pipelines"].([]any)) != 5 {
		t.Fatalf("%s", r.Raw)
	}
	down := helperEnv(t, "crash", nil, nil)
	if d := down.get("/api/v1/engines?check=true", keyAlice).data()["engines"].([]any)[0].(map[string]any); d["status"] != "down" {
		t.Fatalf("%+v", d)
	}
	if rd := down.get("/api/v1/health/ready", ""); rd.Status != 503 || rd.errCode() != "dependency_unavailable" || rd.data()["status"] != "degraded" {
		t.Fatalf("%d %s", rd.Status, rd.Raw)
	}
}

func TestSingleOperationJobsAndValidation(t *testing.T) {
	e := helperEnv(t, "ok", nil, nil)
	id := jobID(t, e.postJSON("/api/v1/jobs", keyAlice, map[string]any{"engine": "helper-engine", "operation": "ping", "input": map[string]any{"params": map[string]any{"output_dir": "../../escape"}}}))
	job := e.wait(id, keyAlice)
	if job["status"] != "succeeded" || job["result"].(map[string]any)["pong"] != true || job["engine"] != "helper-engine" {
		t.Fatalf("%+v", job)
	}
	cases := []struct {
		body any
		want int
		code string
	}{
		{map[string]any{"engine": "nope", "operation": "ping"}, 400, "unknown_engine"},
		{map[string]any{"engine": "helper-engine", "operation": "extract_text"}, 400, "unsupported_operation"},
		{map[string]any{"engine": "helper-engine", "operation": "ping", "bogus": 1}, 400, "invalid_request"},
		{map[string]any{"engine": "helper-engine", "operation": "ping", "timeout_ms": -5}, 400, "invalid_request"},
		{map[string]any{"engine": "helper-engine", "operation": "ping", "input": map[string]any{"refs": []any{map[string]any{"kind": "job_output", "job_id": "x"}}}}, 400, "invalid_request"},
		{map[string]any{"engine": "helper-engine", "operation": "ping", "input": map[string]any{"refs": []any{map[string]any{"id": "a", "kind": "file", "path": "/etc/passwd"}}}}, 403, "forbidden"},
		{map[string]any{"engine": "helper-engine", "operation": "ping", "input": map[string]any{"refs": []any{map[string]any{"id": "a", "kind": "file", "path": "jobs/" + id + "/../../x"}}}}, 403, "forbidden"},
		{map[string]any{"pipeline": "image"}, 400, "invalid_request"},
	}
	for i, c := range cases {
		if r := e.postJSON("/api/v1/jobs", keyAlice, c.body); r.Status != c.want || r.errCode() != c.code {
			t.Errorf("case %d: %d %s", i, r.Status, r.Raw)
		}
	}
	// another user's job files cannot be referenced
	own := map[string]any{"engine": "helper-engine", "operation": "ping", "input": map[string]any{"refs": []any{map[string]any{"id": "a", "kind": "file", "path": "jobs/" + id + "/out/x.png"}}}}
	if r := e.postJSON("/api/v1/jobs", keyBob, own); r.Status != 403 {
		t.Errorf("bob referencing alice's job path: %d %s", r.Status, r.Raw)
	}
	if r := e.postJSON("/api/v1/jobs", keyAlice, own); r.Status != 202 {
		t.Errorf("alice referencing her own path: %d %s", r.Status, r.Raw)
	}
	if r := e.do("POST", "/api/v1/jobs", keyAlice, strings.NewReader("{not json"), map[string]string{"Content-Type": "application/json"}); r.Status != 400 {
		t.Errorf("%d", r.Status)
	}
	if r := e.do("POST", "/api/v1/jobs", keyAlice, strings.NewReader("x"), map[string]string{"Content-Type": "text/plain"}); r.Status != 415 {
		t.Errorf("%d", r.Status)
	}
	big := `{"engine":"helper-engine","operation":"ping","input":{"refs":[{"id":"a","kind":"inline","data":"` + strings.Repeat("a", 1<<21) + `"}]}}`
	if r := e.do("POST", "/api/v1/jobs", keyAlice, strings.NewReader(big), map[string]string{"Content-Type": "application/json"}); r.Status != 413 {
		t.Errorf("oversize JSON: %d", r.Status)
	}
}

func TestUploadValidation(t *testing.T) {
	e := helperEnv(t, "ok", nil, func(c *config.Config) { c.MaxFileBytes = 64 << 10; c.MaxFiles = 2 })
	small, _ := os.ReadFile(filepath.Join(fixturesDir, "text_en.pdf"))
	png, _ := os.ReadFile(filepath.Join(fixturesDir, "en_math.png"))
	check := func(name string, r resp, status int, code string) {
		t.Helper()
		if r.Status != status || (code != "" && r.errCode() != code) {
			t.Errorf("%s: %d %s", name, r.Status, r.Raw)
		}
	}
	check("text file", e.postUpload(keyAlice, nil, upload{name: "notes.pdf", content: []byte("just some text, not a pdf")}), 415, "unsupported_file_type")
	check("exe disguised", e.postUpload(keyAlice, nil, upload{name: "x.png", content: []byte("MZ\x90\x00 executable")}), 415, "unsupported_file_type")
	check("empty", e.postUpload(keyAlice, nil, upload{name: "e.pdf", content: nil}), 400, "empty_file")
	check("no files", e.postUpload(keyAlice, nil), 400, "no_files")
	check("too big", e.postUpload(keyAlice, nil, upload{name: "b.png", content: append(append([]byte{}, png...), bytes.Repeat([]byte{0}, 80<<10)...)}), 413, "payload_too_large")
	check("too many", e.postUpload(keyAlice, nil, upload{name: "1.pdf", content: small}, upload{name: "2.pdf", content: small}, upload{name: "3.pdf", content: small}), 400, "too_many_files")
	check("pdf for image pipeline", e.postUpload(keyAlice, map[string]any{"pipeline": "image"}, upload{name: "a.pdf", content: small}), 400, "invalid_options")
	check("image for pdf pipeline", e.postUpload(keyAlice, map[string]any{"pipeline": "scanned_pdf"}, upload{name: "a.png", content: png}), 400, "invalid_options")
	for name, opts := range map[string]map[string]any{
		"unknown option": {"hack": 1}, "bad pipeline": {"pipeline": "x"}, "bad dpi": {"dpi": 5}, "bad lang": {"languages": "../../etc"},
		"bad pages": {"pages": []int{0}}, "bad confidence": {"min_confidence": 500}, "bad ai op": {"ai": map[string]any{"operation": "rm -rf"}},
		"verify without answer": {"ai": map[string]any{"operation": "verify_answer"}}, "ai text param": {"ai": map[string]any{"operation": "reason_math", "params": map[string]any{"text": "x"}}},
		"ai pipeline with file": {"pipeline": "ai"},
	} {
		check(name, e.postUpload(keyAlice, opts, upload{name: "a.pdf", content: small}), 400, "invalid_options")
	}
	r := e.postUpload(keyAlice, map[string]any{"pipeline": "normal_pdf"}, upload{name: "../../evil\"name.pdf", content: small})
	if r.Status != 202 {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	files := r.data()["files"].([]any)
	f := files[0].(map[string]any)
	if strings.Contains(f["name"].(string), "/") || strings.ContainsAny(f["name"].(string), "\x00\\") || f["path"] != nil {
		t.Fatalf("file name/path leaked or unsafe: %+v", f)
	}
	// no leftovers from rejected uploads: only the one accepted job folder exists
	entries, _ := os.ReadDir(filepath.Join(e.ws.Root, "jobs"))
	if len(entries) != 1 {
		t.Fatalf("rejected uploads left %d folders", len(entries))
	}
}

func TestRateLimit(t *testing.T) {
	e := helperEnv(t, "ok", nil, func(c *config.Config) { c.RatePerMinute = 3 })
	body := map[string]any{"engine": "helper-engine", "operation": "ping"}
	for i := 0; i < 3; i++ {
		if r := e.postJSON("/api/v1/jobs", keyAlice, body); r.Status != 202 {
			t.Fatalf("%d: %d", i, r.Status)
		}
	}
	r := e.postJSON("/api/v1/jobs", keyAlice, body)
	if r.Status != 429 || r.errCode() != "too_many_requests" || r.Header.Get("Retry-After") == "" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	if e.postJSON("/api/v1/jobs", keyBob, body).Status != 202 {
		t.Fatal("limit must be per principal")
	}
}

func TestCancellation(t *testing.T) {
	e := helperEnv(t, "hang", nil, nil)
	id := jobID(t, e.postJSON("/api/v1/jobs", keyAlice, map[string]any{"engine": "helper-engine", "operation": "ping"}))
	deadline := time.Now().Add(5 * time.Second)
	for time.Now().Before(deadline) { // wait until it is really running
		if e.get("/api/v1/jobs/"+id, keyAlice).data()["status"] == "running" {
			break
		}
		time.Sleep(20 * time.Millisecond)
	}
	start := time.Now()
	if r := e.postJSON("/api/v1/jobs/"+id+"/cancel", keyAlice, nil); r.Status != 202 {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	job := e.wait(id, keyAlice)
	if job["status"] != "cancelled" || time.Since(start) > 5*time.Second {
		t.Fatalf("%+v after %v", job, time.Since(start))
	}
	if r := e.postJSON("/api/v1/jobs/"+id+"/cancel", keyAlice, nil); r.Status != 200 || r.data()["status"] != "cancelled" {
		t.Fatalf("cancel of a finished job must be a no-op: %d %s", r.Status, r.Raw)
	}
	if e.get("/api/v1/jobs/"+id+"/result", keyAlice).Status != 404 {
		t.Fatal("cancelled job has no result")
	}
}

func TestQueueingRespectsMaxJobsAndResultNotReady(t *testing.T) {
	e := helperEnv(t, "slow", nil, func(c *config.Config) { c.MaxJobs = 1 })
	var ids []string
	for i := 0; i < 3; i++ {
		ids = append(ids, jobID(t, e.postJSON("/api/v1/jobs", keyAlice, map[string]any{"engine": "helper-engine", "operation": "ping"})))
	}
	if r := e.get("/api/v1/jobs/"+ids[2]+"/result", keyAlice); r.Status != 409 || r.errCode() != "not_ready" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	for _, id := range ids {
		if j := e.wait(id, keyAlice); j["status"] != "succeeded" {
			t.Fatalf("%+v", j)
		}
	}
}

func TestRetryRulesAndJobExpiry(t *testing.T) {
	e := helperEnv(t, "ok", nil, nil)
	id := jobID(t, e.postJSON("/api/v1/jobs", keyAlice, map[string]any{"engine": "helper-engine", "operation": "ping"}))
	e.wait(id, keyAlice)
	if r := e.postJSON("/api/v1/jobs/"+id+"/retry", keyAlice, nil); r.Status != 409 || r.errCode() != "not_retryable" {
		t.Fatalf("succeeded/single-op jobs are not retryable: %d %s", r.Status, r.Raw)
	}
	// work-dir cleanup removes finished jobs' folders after the TTL
	j, _ := e.store.Get(context.Background(), id)
	_ = os.MkdirAll(filepath.Join(e.ws.Root, "jobs", j.JobID, "out"), 0o700)
	n, err := e.ws.Cleanup(context.Background(), e.store, -time.Hour, nil)
	if err != nil || n != 1 {
		t.Fatalf("cleanup: %d %v", n, err)
	}
	if _, err := os.Stat(filepath.Join(e.ws.Root, "jobs", j.JobID)); !os.IsNotExist(err) {
		t.Fatal("job folder should be gone")
	}
}

func TestResultJSONIsValidEnvelope(t *testing.T) {
	e := helperEnv(t, "ok", nil, nil)
	id := jobID(t, e.postJSON("/api/v1/jobs", keyAlice, map[string]any{"engine": "helper-engine", "operation": "ping"}))
	e.wait(id, keyAlice)
	r := e.get("/api/v1/jobs/"+id+"/result", keyAlice)
	var b map[string]any
	if json.Unmarshal(r.Raw, &b) != nil || b["ok"] != true || r.Status != 200 {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
}

func TestReadinessFailsWhenARequiredEngineIsNotInstalled(t *testing.T) {
	e := helperEnv(t, "ok", nil, func(c *config.Config) { c.RequiredEngines = []string{"helper-engine", "ocr-engine"} })
	rd := e.get("/api/v1/health/ready", "")
	if rd.Status != 503 || rd.data()["status"] != "degraded" || !strings.Contains(string(rd.Raw), "ocr-engine (not installed)") {
		t.Fatalf("a missing required engine must make readiness fail: %d %s", rd.Status, rd.Raw)
	}
	ok := helperEnv(t, "ok", nil, func(c *config.Config) { c.RequiredEngines = []string{"helper-engine"} })
	if rd := ok.get("/api/v1/health/ready", ""); rd.Status != 200 {
		t.Fatalf("%d %s", rd.Status, rd.Raw)
	}
}

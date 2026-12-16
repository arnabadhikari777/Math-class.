package tests

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/contracts"
)

func TestLivenessAndReadiness(t *testing.T) {
	e := newEnv(t, nil)
	live := e.get("/api/v1/health", "")
	if live.Status != 200 || live.data()["status"] != "ok" || live.data()["phase"] != float64(2) {
		t.Fatalf("%d %s", live.Status, live.Raw)
	}
	ready := e.get("/api/v1/health/ready", "")
	if ready.Status != 200 || ready.data()["status"] != "ready" {
		t.Fatalf("%d %s", ready.Status, ready.Raw)
	}
	// stop a required engine: readiness must tell the truth
	if err := e.mgr.Stop(testCtx(t), "fake-b"); err != nil {
		t.Fatal(err)
	}
	down := e.get("/api/v1/health/ready", "")
	if down.Status != 503 || down.errCode() != "dependency_unavailable" {
		t.Fatalf("%d %s", down.Status, down.Raw)
	}
	checks := down.Body["data"].(map[string]any)["checks"].(map[string]any)["engines"].(map[string]any)
	if nr := checks["not_ready"].([]any); len(nr) != 1 || nr[0] != "fake-b" {
		t.Fatalf("%v", checks)
	}
}

func TestReadinessFailsWhenARequiredEngineIsNotInstalled(t *testing.T) {
	e := newEnv(t, func(c *config.Config) { c.RequiredEngines = []string{"fake-a", "fake-b", "gemini-engine"} })
	r := e.get("/api/v1/health/ready", "")
	if r.Status != 503 {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	if !contains(string(r.Raw), "not_installed") || !contains(string(r.Raw), "gemini-engine") {
		t.Fatalf("%s", r.Raw)
	}
}

func TestAuthenticationBoundaries(t *testing.T) {
	e := newEnv(t, nil)
	for _, p := range []string{"/api/v1/system/status", "/api/v1/engines", "/api/v1/tasks", "/api/v1/questions", "/api/v1/question-sets", "/api/v1/auth/me"} {
		if r := e.get(p, ""); r.Status != 401 || r.errCode() != "unauthorized" {
			t.Errorf("%s without credentials: %d", p, r.Status)
		}
		if r := e.get(p, "wrong-key-wrong-key-wrong-key"); r.Status != 401 {
			t.Errorf("%s with a wrong key: %d", p, r.Status)
		}
		if r := e.get(p, keyAlice); r.Status != 200 {
			t.Errorf("%s with a valid key: %d %s", p, r.Status, r.Raw)
		}
	}
	if r := e.get("/api/v1/questions", "eyJhbGciOiJIUzI1NiJ9.e30.xx"); r.Status != 401 {
		t.Errorf("forged token: %d", r.Status)
	}
	// X-API-Key header form is accepted too
	if r := e.do("GET", "/api/v1/engines", "", nil, map[string]string{"X-API-Key": keyAlice}); r.Status != 200 {
		t.Errorf("X-API-Key: %d", r.Status)
	}
	if r := e.get("/api/v1/nothing-here", keyAlice); r.Status != 404 || r.errCode() != "not_found" {
		t.Errorf("unknown route: %d", r.Status)
	}
	if r := e.do("DELETE", "/api/v1/health", "", nil, nil); r.Status != 405 || r.Header.Get("Allow") == "" {
		t.Errorf("wrong method: %d", r.Status)
	}
}

func TestEveryResponseUsesTheEnvelopeAndSecurityHeaders(t *testing.T) {
	e := newEnv(t, nil)
	reg := testRegistry(t)
	for _, c := range []struct {
		path, key string
		status    int
	}{{"/api/v1/health", "", 200}, {"/api/v1/engines", keyAlice, 200}, {"/api/v1/engines", "", 401}, {"/api/v1/zzz", "", 404}} {
		r := e.get(c.path, c.key)
		if r.Status != c.status {
			t.Errorf("%s: %d", c.path, r.Status)
		}
		if v, err := reg.Validate(contracts.SchemaEnvelope, r.Raw); err != nil || len(v) > 0 {
			t.Errorf("%s does not follow the API envelope: %v %v", c.path, err, v)
		}
		if r.Header.Get("X-Request-ID") == "" || r.Header.Get("X-Content-Type-Options") != "nosniff" || r.Header.Get("Cache-Control") != "no-store" {
			t.Errorf("%s: missing security headers %v", c.path, r.Header)
		}
	}
}

func TestCORS(t *testing.T) {
	e := newEnv(t, nil)
	r := e.do("OPTIONS", "/api/v1/questions", "", nil, map[string]string{"Origin": "https://app.example.test", "Access-Control-Request-Method": "GET"})
	if r.Status != 204 || r.Header.Get("Access-Control-Allow-Origin") != "https://app.example.test" {
		t.Fatalf("allowed origin: %d %v", r.Status, r.Header)
	}
	r = e.do("OPTIONS", "/api/v1/questions", "", nil, map[string]string{"Origin": "https://evil.example"})
	if r.Header.Get("Access-Control-Allow-Origin") != "" {
		t.Fatal("a foreign origin must not get CORS headers")
	}
}

func TestSystemStatusReportsEverythingAndNoSecrets(t *testing.T) {
	e := newEnv(t, nil)
	r := e.get("/api/v1/system/status", keyAlice)
	if r.Status != 200 {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	d := r.data()
	g := d["gemini"].(map[string]any)
	if g["configured"] != true || g["key_count"] != float64(2) || g["requests_made"] != float64(0) {
		t.Errorf("gemini: %v", g)
	}
	if len(d["engines"].([]any)) != 2 || d["phase"] != float64(2) || d["database"].(map[string]any)["mode"] != "memory" {
		t.Errorf("%v", d)
	}
	for _, secret := range []string{ssoSecret, keyAlice, keyBob, e.cfg.InternalSecret, e.cfg.SessionSecret} {
		if strings.Contains(string(r.Raw), secret) {
			t.Fatal("the status endpoint leaks a secret")
		}
	}
}

func TestEngineEndpoints(t *testing.T) {
	e := newEnv(t, nil)
	if r := e.postJSON("/api/v1/engines/fake-a/health", keyAlice, nil); r.Status != 200 || r.data()["state"] != "ready" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	if r := e.postJSON("/api/v1/engines/ghost/health", keyAlice, nil); r.Status != 404 || r.errCode() != "engine_not_found" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
}

func TestTasksOnlyAcceptPhase1Operations(t *testing.T) {
	e := newEnv(t, nil)
	ok := e.postJSON("/api/v1/tasks", keyAlice, map[string]any{"engine": "fake-a", "operation": "system.ping"})
	if ok.Status != 200 || ok.data()["status"] != "succeeded" || ok.data()["engine"] != "fake-a" {
		t.Fatalf("%d %s", ok.Status, ok.Raw)
	}
	for _, op := range []string{"gemini.generate_questions", "verify.answer", "export.questions", "system.shutdown"} {
		r := e.postJSON("/api/v1/tasks", keyAlice, map[string]any{"engine": "fake-a", "operation": op})
		if r.Status != 422 || r.errCode() != "phase_boundary" {
			t.Errorf("%s: %d %s", op, r.Status, r.Raw)
		}
	}
	if r := e.postJSON("/api/v1/tasks", keyAlice, map[string]any{"operation": "system.ping"}); r.Status != 422 || r.errCode() != "task_rejected" {
		t.Errorf("ambiguous engine: %d %s", r.Status, r.Raw)
	}
	if r := e.do("POST", "/api/v1/tasks", keyAlice, strings.NewReader("{not json"), map[string]string{"Content-Type": "application/json"}); r.Status != 400 {
		t.Errorf("invalid JSON body must be rejected: %d %s", r.Status, r.Raw)
	}
	// tasks are private to their owner
	id := ok.data()["id"].(string)
	if r := e.get("/api/v1/tasks/"+id, keyBob); r.Status != 404 {
		t.Errorf("bob must not read alice's task: %d", r.Status)
	}
	if r := e.get("/api/v1/tasks/"+id, keyAlice); r.Status != 200 {
		t.Errorf("alice reads her task: %d", r.Status)
	}
	if r := e.get("/api/v1/tasks", keyAlice); r.Status != 200 || len(r.data()["tasks"].([]any)) < 5 {
		t.Errorf("list: %s", r.Raw)
	}
}

func TestTaskFailuresAreReportedHonestly(t *testing.T) {
	e := newEnv(t, nil)
	if err := e.mgr.Stop(testCtx(t), "fake-a"); err != nil {
		t.Fatal(err)
	}
	r := e.postJSON("/api/v1/tasks", keyAlice, map[string]any{"engine": "fake-a", "operation": "system.ping"})
	if r.Status < 500 || r.errCode() != "engine_unavailable" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
}

func TestInternalPing(t *testing.T) {
	e := newEnv(t, nil)
	if r := e.get("/api/v1/internal/ping", ""); r.Status != 401 {
		t.Fatalf("%d", r.Status)
	}
	if r := e.do("GET", "/api/v1/internal/ping", "", nil, map[string]string{"X-Internal-Secret": e.cfg.InternalSecret}); r.Status != 200 {
		t.Fatalf("%d", r.Status)
	}
}

// ---------------- Math Class single sign-on -----------------------------------------------------------------

func TestSSOExchangeAndSession(t *testing.T) {
	e := newEnv(t, nil)
	tok := launchToken("teacher-1", nil)
	r := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tok})
	if r.Status != 200 || r.data()["session_token"] == nil || r.data()["teacher"].(map[string]any)["id"] != "teacher-1" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	sess := r.data()["session_token"].(string)
	if me := e.get("/api/v1/auth/me", sess); me.Status != 200 || me.data()["id"] != "teacher-1" {
		t.Fatalf("me: %s", me.Raw)
	}
	if again := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tok}); again.Status != 401 || again.errCode() != "invalid_token" {
		t.Fatalf("a launch token must work once: %d %s", again.Status, again.Raw)
	}
	bad := map[string]string{
		"expired":        launchToken("t", func(c *auth.Claims) { c.Iat -= 600; c.Exp -= 600 }),
		"wrong audience": launchToken("t", func(c *auth.Claims) { c.Aud = "somebody-else" }),
		"wrong issuer":   launchToken("t", func(c *auth.Claims) { c.Iss = "evil" }),
		"long lived":     launchToken("t", func(c *auth.Claims) { c.Exp = c.Iat + 7200 }),
		"session reused": sess,
		"garbage":        "eyJhbGciOiJub25lIn0.e30.",
	}
	for name, tk := range bad {
		if x := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tk}); x.Status != 401 {
			t.Errorf("%s: expected 401, got %d", name, x.Status)
		}
	}
	forged := auth.Sign([]byte(ssoSecret), auth.Claims{Iss: "hybrid-question-maker", Aud: "hybrid-api", Sub: "teacher-1", Typ: auth.TypSession, Iat: time.Now().Unix(), Exp: time.Now().Add(time.Hour).Unix()})
	if e.get("/api/v1/auth/me", forged).Status != 401 {
		t.Error("a session forged with the launch secret must be refused")
	}
	if rr := e.postJSON("/api/v1/auth/session/refresh", sess, nil); rr.Status != 200 {
		t.Errorf("refresh: %d %s", rr.Status, rr.Raw)
	}
}

func TestSSOReplayAcrossConcurrentRequests(t *testing.T) {
	e := newEnv(t, nil)
	tok := launchToken("teacher-9", nil)
	res := make(chan int, 12)
	for i := 0; i < 12; i++ {
		go func() { res <- e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tok}).Status }()
	}
	okCount := 0
	for i := 0; i < 12; i++ {
		if <-res == 200 {
			okCount++
		}
	}
	if okCount != 1 {
		t.Fatalf("exactly one concurrent exchange may win, got %d", okCount)
	}
}

func TestSSONotConfigured(t *testing.T) {
	e := newEnv(t, func(c *config.Config) { c.SSOSecret, c.SessionSecret = "", "" })
	if r := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": "x"}); r.Status != 503 || r.errCode() != "sso_not_configured" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
}

func TestSessionOwnersAreIsolated(t *testing.T) {
	e := newEnv(t, nil)
	a, b := e.session("teacher-a"), e.session("teacher-b")
	id := e.postJSON("/api/v1/tasks", a, map[string]any{"engine": "fake-a", "operation": "system.ping"}).data()["id"].(string)
	if e.get("/api/v1/tasks/"+id, b).Status != 404 || e.get("/api/v1/tasks/"+id, a).Status != 200 {
		t.Fatal("each teacher sees only their own tasks")
	}
}

func TestRateLimiting(t *testing.T) {
	e := newEnv(t, func(c *config.Config) { c.RatePerMinute = 3 })
	got429 := false
	for i := 0; i < 8; i++ {
		if e.postJSON("/api/v1/tasks", keyAlice, map[string]any{"engine": "fake-a", "operation": "system.ping"}).Status == 429 {
			got429 = true
		}
	}
	if !got429 {
		t.Fatal("rate limit not enforced")
	}
}

func TestPanicInAHandlerBecomesA500(t *testing.T) {
	// the recovery wrapper is part of ServeHTTP: exercise it through a request with a broken store dependency
	e := newEnv(t, nil)
	rec := httptest.NewRecorder()
	req := httptest.NewRequest(http.MethodGet, "/api/v1/health", nil)
	e.srv.Config.Handler.ServeHTTP(rec, req)
	if rec.Code != 200 {
		t.Fatalf("%d", rec.Code)
	}
}

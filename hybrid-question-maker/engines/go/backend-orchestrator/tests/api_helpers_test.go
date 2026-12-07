package tests

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
	"hybridquestionmaker/orchestrator/internal/questions"
	"hybridquestionmaker/orchestrator/internal/registry"
	"hybridquestionmaker/orchestrator/internal/service"
	"hybridquestionmaker/orchestrator/internal/workspace"
)

const fixturesDir = "../../../../shared/fixtures"

const (
	keyAlice = "alice-key-0123456789abcdef"
	keyBob   = "bob-key-0123456789abcdefgh"
	keyAdmin = "admin-key-0123456789abcdefg"

	ssoSecret = "sso-secret-0123456789abcdef-0123456789"
)

type env struct {
	t     *testing.T
	srv   *httptest.Server
	store jobs.Store
	svc   *service.Service
	ws    *workspace.Workspace
	cfg   config.Config
}

func testConfig(t *testing.T) config.Config {
	return config.Config{
		Env: "testing", AllowedOrigins: []string{"https://app.example.test"}, InternalSecret: "internal-secret-0123456789abcdef-xyz",
		APIKeys:   []config.APIKey{{Name: "alice", Key: keyAlice}, {Name: "bob", Key: keyBob}, {Name: "root", Key: keyAdmin}},
		SSOSecret: ssoSecret, SSOIssuer: "math-class", SSOAudience: "hybrid-question-maker", SessionSecret: "session-secret-0123456789abcdef-xyz", SessionTTL: 2 * time.Hour, SessionMaxAge: 12 * time.Hour,
		MaxFileBytes: 20 << 20, MaxTotalBytes: 60 << 20, MaxFiles: 5, MaxJobs: 2, PageWorkers: 2, JobTimeout: 3 * time.Minute, RatePerMinute: 1000, EngineRetries: 2,
	}
}

// newEnv wires the real API over the given registry with an in-memory store and a temp work dir.
func newEnv(t *testing.T, reg *registry.Registry, mod func(*config.Config)) *env {
	t.Helper()
	cfg := testConfig(t)
	if mod != nil {
		mod(&cfg)
	}
	ws, err := workspace.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	store := jobs.NewMemory()
	mgr := orchestrator.New(reg, store, orchestrator.RetryPolicy{MaxAttempts: cfg.EngineRetries, BaseDelay: 5 * time.Millisecond, MaxDelay: 20 * time.Millisecond})
	mgr.SetWorkDir(ws.Root)
	svc := service.New(mgr, store, ws, service.Config{MaxJobs: cfg.MaxJobs, PageWorkers: cfg.PageWorkers, JobTimeout: cfg.JobTimeout}, slog.New(slog.NewTextHandler(io.Discard, nil)))
	qs := questions.NewMemory()
	svc.SetQuestionStore(qs)
	srv := httptest.NewServer(api.New(cfg, store, svc, slog.New(slog.NewTextHandler(io.Discard, nil)), "memory"))
	t.Cleanup(func() { srv.Close(); svc.Shutdown(context.Background()) })
	return &env{t, srv, store, svc, ws, cfg}
}

// realEnv uses the four real engines (needs python3 + PyMuPDF + sympy and the C++ engines built into ./build).
func realEnv(t *testing.T, mod func(*config.Config)) *env {
	t.Helper()
	reg, err := registry.Discover(enginesRoot)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := exec.LookPath("python3"); err != nil {
		t.Skip("python3 not on PATH")
	}
	for _, e := range reg.List() {
		if e.Language == "cpp" {
			if _, err := os.Stat(filepath.Join(e.Dir, e.Command[0])); err != nil {
				t.Skip("C++ engine not built: " + e.Name)
			}
		}
	}
	if out, err := exec.Command("python3", "-c", "import pymupdf, sympy").CombinedOutput(); err != nil {
		t.Skip("python deps missing: " + string(out))
	}
	return newEnv(t, reg, mod)
}

type resp struct {
	Status int
	Header http.Header
	Body   map[string]any
	Raw    []byte
}

func (r resp) data() map[string]any { d, _ := r.Body["data"].(map[string]any); return d }
func (r resp) errCode() string {
	e, _ := r.Body["error"].(map[string]any)
	c, _ := e["code"].(string)
	return c
}

func (e *env) do(method, path, key string, body io.Reader, headers map[string]string) resp {
	e.t.Helper()
	req, err := http.NewRequest(method, e.srv.URL+path, body)
	if err != nil {
		e.t.Fatal(err)
	}
	if key != "" {
		req.Header.Set("Authorization", "Bearer "+key)
	}
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	res, err := http.DefaultClient.Do(req)
	if err != nil {
		e.t.Fatal(err)
	}
	defer res.Body.Close()
	raw, _ := io.ReadAll(res.Body)
	out := resp{Status: res.StatusCode, Header: res.Header, Raw: raw}
	_ = json.Unmarshal(raw, &out.Body)
	return out
}

func (e *env) get(path, key string) resp { return e.do("GET", path, key, nil, nil) }
func (e *env) postJSON(path, key string, v any) resp {
	b, _ := json.Marshal(v)
	return e.do("POST", path, key, bytes.NewReader(b), map[string]string{"Content-Type": "application/json"})
}

type upload struct {
	name, fixture string
	content       []byte
}

func (e *env) postUpload(key string, options map[string]any, files ...upload) resp {
	e.t.Helper()
	var buf bytes.Buffer
	mw := multipart.NewWriter(&buf)
	if options != nil {
		b, _ := json.Marshal(options)
		_ = mw.WriteField("options", string(b))
	}
	for _, f := range files {
		content := f.content
		if f.fixture != "" {
			var err error
			if content, err = os.ReadFile(filepath.Join(fixturesDir, f.fixture)); err != nil {
				e.t.Fatal(err)
			}
		}
		part, _ := mw.CreateFormFile("files", f.name)
		_, _ = part.Write(content)
	}
	_ = mw.Close()
	return e.do("POST", "/api/v1/jobs", key, &buf, map[string]string{"Content-Type": mw.FormDataContentType()})
}

// wait polls a job until it reaches a terminal state.
func (e *env) wait(id, key string) map[string]any {
	e.t.Helper()
	deadline := time.Now().Add(2 * time.Minute)
	for time.Now().Before(deadline) {
		r := e.get("/api/v1/jobs/"+id, key)
		if r.Status != 200 {
			e.t.Fatalf("poll %s: %d %s", id, r.Status, r.Raw)
		}
		d := r.data()
		switch d["status"] {
		case "succeeded", "failed", "cancelled":
			return d
		}
		time.Sleep(50 * time.Millisecond)
	}
	e.t.Fatalf("job %s did not finish", id)
	return nil
}

func (e *env) result(id, key string) map[string]any {
	e.t.Helper()
	r := e.get("/api/v1/jobs/"+id+"/result", key)
	if r.Status != 200 {
		e.t.Fatalf("result %s: %d %s", id, r.Status, r.Raw)
	}
	return r.data()
}

func jobID(t *testing.T, r resp) string {
	t.Helper()
	if r.Status != 202 {
		t.Fatalf("expected 202 got %d: %s", r.Status, r.Raw)
	}
	return r.data()["job_id"].(string)
}

func pages(c map[string]any) []map[string]any {
	var out []map[string]any
	for _, p := range c["pages"].([]any) {
		out = append(out, p.(map[string]any))
	}
	return out
}

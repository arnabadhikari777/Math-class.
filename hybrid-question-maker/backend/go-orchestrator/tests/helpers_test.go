package tests

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
	"hybridquestionmaker/orchestrator/internal/questionbank"
	"hybridquestionmaker/orchestrator/internal/scheduler"
)

const (
	keyAlice  = "alice-key-0123456789abcdef"
	keyBob    = "bob-key-0123456789abcdefgh"
	ssoSecret = "sso-secret-0123456789abcdef-0123456789"
)

func repoRoot() string {
	_, f, _, _ := runtime.Caller(0)
	return filepath.Clean(filepath.Join(filepath.Dir(f), "..", "..", ".."))
}

func discard() *slog.Logger { return slog.New(slog.NewTextHandler(io.Discard, nil)) }

func testRegistry(t testing.TB) *contracts.Registry {
	t.Helper()
	r, err := contracts.LoadDir(filepath.Join(repoRoot(), "shared", "contracts", "schemas"))
	if err != nil {
		t.Fatal(err)
	}
	return r
}

// ---- fake engines -----------------------------------------------------------------------------------------

func fakeScript(t testing.TB) string {
	t.Helper()
	p, _ := filepath.Abs("testdata/fake_engine.py")
	if _, err := os.Stat(p); err != nil {
		t.Fatal(err)
	}
	return p
}

func fakeManifest(t testing.TB, name, mode string, extra map[string]string) contracts.Manifest {
	env := map[string]string{"FAKE_MODE": mode, "FAKE_NAME": name}
	for k, v := range extra {
		env[k] = v
	}
	return contracts.Manifest{Name: name, Version: "0.0.1", Language: "python", Kind: "utility", ProtocolVersion: "2",
		Operations: []string{"system.ping", "system.health", "system.describe", "system.shutdown"},
		Command:    []string{"python3", fakeScript(t)}, Env: env, StartupTimeoutMS: 5000, RequestTimeoutMS: 5000}
}

func newFake(t testing.TB, reg *contracts.Registry, name, mode string, extra map[string]string) *engine_manager.ProcessEngine {
	t.Helper()
	return engine_manager.NewProcessEngine(fakeManifest(t, name, mode, extra), t.TempDir(), discard(), reg.ParseResponse)
}

func newManager(t testing.TB, reg *contracts.Registry, engines ...engine_manager.Engine) *engine_manager.Manager {
	t.Helper()
	m := engine_manager.New(reg, discard())
	for _, e := range engines {
		if err := m.Register(e); err != nil {
			t.Fatal(err)
		}
	}
	t.Cleanup(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		m.StopAll(ctx)
	})
	return m
}

// ---- HTTP test environment ---------------------------------------------------------------------------------

type env struct {
	t     *testing.T
	srv   *httptest.Server
	mgr   *engine_manager.Manager
	sched *scheduler.Scheduler
	cfg   config.Config
	store questionbank.Store
}

func testConfig() config.Config {
	return config.Config{Env: "testing", AllowedOrigins: []string{"https://app.example.test"}, InternalSecret: "internal-secret-0123456789abcdef-xyz",
		APIKeys:   []config.APIKey{{Name: "alice", Key: keyAlice}, {Name: "bob", Key: keyBob}},
		SSOSecret: ssoSecret, SSOIssuer: "math-class", SSOAudience: "hybrid-question-maker", SessionSecret: "session-secret-0123456789abcdef-xyz",
		SessionTTL: 2 * time.Hour, SessionMaxAge: 12 * time.Hour, RatePerMinute: 1000, EngineRetries: 3,
		RequiredEngines: []string{"fake-a", "fake-b"}, Gemini: config.Gemini{KeyCount: 2, DefaultModel: "gemini-test"}}
}

// newEnv wires the real HTTP layer over an in-memory question store and two fake (python) engines.
func newEnv(t *testing.T, mod func(*config.Config)) *env {
	t.Helper()
	reg := testRegistry(t)
	cfg := testConfig()
	if mod != nil {
		mod(&cfg)
	}
	mgr := newManager(t, reg, newFake(t, reg, "fake-a", "normal", nil), newFake(t, reg, "fake-b", "normal", nil))
	if errs := mgr.StartAll(testCtx(t)); len(errs) > 0 {
		t.Fatalf("fake engines did not start: %v", errs)
	}
	sched := scheduler.New(mgr, cfg.EngineRetries, discard())
	store := questionbank.NewMemory()
	srv := httptest.NewServer(api.New(api.Deps{Cfg: cfg, Log: discard(), Questions: store, Manager: mgr, Scheduler: sched, Contracts: reg, DBInit: "memory"}))
	t.Cleanup(srv.Close)
	return &env{t, srv, mgr, sched, cfg, store}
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
func (e *env) send(method, path, key string, v any) resp {
	b, _ := json.Marshal(v)
	return e.do(method, path, key, bytes.NewReader(b), map[string]string{"Content-Type": "application/json"})
}
func (e *env) postJSON(path, key string, v any) resp { return e.send("POST", path, key, v) }

func launchToken(sub string, mod func(*auth.Claims)) string {
	now := time.Now()
	c := auth.Claims{Iss: "math-class", Aud: "hybrid-question-maker", Sub: sub, Name: "Teacher " + sub, Typ: auth.TypLaunch, Iat: now.Unix(),
		Exp: now.Add(60 * time.Second).Unix(), Jti: auth.RandomID(18)}
	if mod != nil {
		mod(&c)
	}
	return auth.Sign([]byte(ssoSecret), c)
}

func (e *env) session(sub string) string {
	e.t.Helper()
	r := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": launchToken(sub, nil)})
	if r.Status != 200 {
		e.t.Fatalf("exchange: %d %s", r.Status, r.Raw)
	}
	return r.data()["session_token"].(string)
}

func contains(s, sub string) bool { return strings.Contains(s, sub) }

package tests

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
)

func ins(engine, op string, timeout time.Duration) engine_manager.Instruction {
	return engine_manager.Instruction{TaskID: contracts.NewID("task-"), Engine: engine, Operation: op, Timeout: timeout}
}

func TestManagerInitialisesEmptyAndReportsNothing(t *testing.T) {
	m := engine_manager.New(testRegistry(t), discard())
	if len(m.Names()) != 0 || len(m.Status()) != 0 || len(m.Missing([]string{"x"})) != 1 {
		t.Fatal("a new manager must be empty")
	}
	if r := m.Execute(testCtx(t), ins("ghost", "system.ping", 0)); r.Err == nil || r.Err.Code != contracts.ErrEngineUnavailable {
		t.Fatalf("unknown engine: %+v", r)
	}
}

func TestRegistrationInterface(t *testing.T) {
	reg := testRegistry(t)
	m := engine_manager.New(reg, discard())
	if err := m.Register(newFake(t, reg, "fake-a", "normal", nil)); err != nil {
		t.Fatal(err)
	}
	if err := m.Register(newFake(t, reg, "fake-a", "normal", nil)); err == nil {
		t.Error("duplicate engine name must be refused")
	}
	future := fakeManifest(t, "fake-future", "normal", nil)
	future.Operations = append(future.Operations, "gemini.generate_questions")
	err := m.Register(engine_manager.NewProcessEngine(future, t.TempDir(), discard(), reg.ParseResponse))
	if err == nil || !strings.Contains(err.Error(), contracts.ErrPhaseBoundary) {
		t.Errorf("an engine that declares a business operation must be refused in Phase 1, got %v", err)
	}
	noHealth := fakeManifest(t, "fake-nohealth", "normal", nil)
	noHealth.Operations = []string{"system.ping"}
	if err := m.Register(engine_manager.NewProcessEngine(noHealth, t.TempDir(), discard(), reg.ParseResponse)); err == nil {
		t.Error("an engine without the lifecycle/health operations must be refused")
	}
	oldProto := fakeManifest(t, "fake-old", "normal", nil)
	oldProto.ProtocolVersion = "1"
	if err := m.Register(engine_manager.NewProcessEngine(oldProto, t.TempDir(), discard(), reg.ParseResponse)); err == nil {
		t.Error("protocol v1 engines must be refused")
	}
	if got := m.Names(); len(got) != 1 || got[0] != "fake-a" {
		t.Errorf("registered: %v", got)
	}
}

func TestDiscoverFindsManifestsAndReportsBrokenOnes(t *testing.T) {
	reg := testRegistry(t)
	root := t.TempDir()
	write := func(rel, content string) {
		p := filepath.Join(root, rel)
		_ = os.MkdirAll(filepath.Dir(p), 0o755)
		if err := os.WriteFile(p, []byte(content), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	good := `{"name":"good-engine","version":"0.1.0","language":"rust","kind":"verification","protocol_version":"2","operations":["system.ping","system.health","system.shutdown"],"command":["./x"]}`
	write("rust/good/engine.json", good)
	write("python/broken/engine.json", `{"name":"x"}`)
	write("java/future/engine.json", strings.Replace(strings.Replace(good, "good-engine", "future-engine", 1), `"system.ping"`, `"export.questions","system.ping"`, 1))
	m := engine_manager.New(reg, discard())
	problems := m.Discover(root)
	if len(m.Names()) != 1 || m.Names()[0] != "good-engine" || len(problems) != 2 {
		t.Fatalf("names=%v problems=%+v", m.Names(), problems)
	}
}

func TestStartHealthStopLifecycle(t *testing.T) {
	reg := testRegistry(t)
	e := newFake(t, reg, "fake-a", "normal", nil)
	m := newManager(t, reg, e)
	if st := m.Status()[0]; st.State != engine_manager.StateRegistered || st.Alive {
		t.Fatalf("before start: %+v", st)
	}
	if err := m.Start(testCtx(t), "fake-a"); err != nil {
		t.Fatal(err)
	}
	rep, err := m.CheckHealth(testCtx(t), "fake-a")
	if err != nil || rep.State != engine_manager.StateReady || rep.Error != nil {
		t.Fatalf("%v %+v", err, rep)
	}
	st := m.Status()[0]
	if !st.Alive || st.PID == 0 || st.State != engine_manager.StateReady || st.RSSKB <= 0 || st.Health == nil {
		t.Fatalf("running: %+v", st)
	}
	if res := m.Resources(); res.EngineRSSKB["fake-a"] <= 0 || res.Goroutines == 0 {
		t.Fatalf("resources: %+v", res)
	}
	if len(m.RequiredReady([]string{"fake-a"})) != 0 {
		t.Error("a ready engine must satisfy RequiredReady")
	}
	if err := m.Stop(testCtx(t), "fake-a"); err != nil {
		t.Fatal(err)
	}
	if st := m.Status()[0]; st.Alive || st.State != engine_manager.StateStopped {
		t.Fatalf("after stop: %+v", st)
	}
	if r := m.Execute(testCtx(t), ins("fake-a", "system.ping", 0)); r.Err == nil || r.Err.Code != contracts.ErrEngineUnavailable {
		t.Fatalf("a stopped engine must not be restarted implicitly: %+v", r)
	}
	if err := m.Start(testCtx(t), "fake-a"); err != nil {
		t.Fatalf("explicit restart after stop: %v", err)
	}
}

func TestDegradedEngineIsReported(t *testing.T) {
	reg := testRegistry(t)
	m := newManager(t, reg, newFake(t, reg, "fake-a", "degraded", nil))
	if err := m.Start(testCtx(t), "fake-a"); err != nil {
		t.Fatal(err)
	}
	rep, _ := m.CheckHealth(testCtx(t), "fake-a")
	if rep.State != engine_manager.StateDegraded {
		t.Fatalf("%+v", rep)
	}
	if len(m.RequiredReady([]string{"fake-a"})) != 1 {
		t.Error("a degraded engine is not ready")
	}
}

func TestEngineThatSpeaksFirstIsRejected(t *testing.T) {
	reg := testRegistry(t)
	m := newManager(t, reg, newFake(t, reg, "fake-a", "noisy_start", nil))
	err := m.Start(testCtx(t), "fake-a")
	if err == nil {
		t.Fatal("an engine that writes before being instructed must fail its startup handshake")
	}
	if st := m.Status()[0]; st.State != engine_manager.StateUnavailable || st.Alive {
		t.Fatalf("%+v", st)
	}
}

func TestEngineFailuresAreReportedWithContractCodes(t *testing.T) {
	reg := testRegistry(t)
	cases := []struct{ mode, code string }{
		{"crash_on_health", contracts.ErrEngineCrashed},
		{"bad_response", contracts.ErrInvalidResponse},
		{"wrong_id", contracts.ErrInvalidResponse},
		{"wrong_name", contracts.ErrInvalidResponse},
	}
	for _, c := range cases {
		t.Run(c.mode, func(t *testing.T) {
			e := newFake(t, reg, "fake-a", c.mode, nil)
			m := newManager(t, reg, e)
			ctx := testCtx(t)
			if c.mode == "wrong_id" || c.mode == "wrong_name" {
				// these answer ping wrongly, so the startup handshake itself must fail
				if err := m.Start(ctx, "fake-a"); err == nil {
					t.Fatal("handshake must fail")
				}
				if st := m.Status()[0]; st.State != engine_manager.StateUnavailable {
					t.Fatalf("%+v", st)
				}
				return
			}
			if err := m.Start(ctx, "fake-a"); err != nil {
				t.Fatal(err)
			}
			rep, _ := m.CheckHealth(ctx, "fake-a")
			if rep.Error == nil || rep.Error.Code != c.code || rep.State != engine_manager.StateUnavailable {
				t.Fatalf("%+v", rep)
			}
			if m.Status()[0].LastError == "" {
				t.Error("the last error must be kept for diagnostics")
			}
		})
	}
}

func TestTimeoutKillsTheEngine(t *testing.T) {
	reg := testRegistry(t)
	e := newFake(t, reg, "fake-a", "hang_on_health", nil)
	m := newManager(t, reg, e)
	if err := m.Start(testCtx(t), "fake-a"); err != nil {
		t.Fatal(err)
	}
	t0 := time.Now()
	r := m.Execute(testCtx(t), ins("fake-a", "system.health", 400*time.Millisecond))
	if r.Err == nil || r.Err.Code != contracts.ErrEngineTimeout || !r.Err.Retryable {
		t.Fatalf("%+v", r)
	}
	if time.Since(t0) > 3*time.Second {
		t.Error("timeout was not enforced")
	}
	time.Sleep(200 * time.Millisecond)
	if e.Alive() {
		t.Error("an engine that timed out has an unknown protocol state and must be killed")
	}
}

func TestCrashedEngineIsRestartedOnNextInstruction(t *testing.T) {
	reg := testRegistry(t)
	state := filepath.Join(t.TempDir(), "crashed")
	e := newFake(t, reg, "fake-a", "crash_once", map[string]string{"FAKE_STATE_FILE": state})
	m := newManager(t, reg, e)
	// the first process life crashes on its very first request, i.e. during the startup ping
	if err := m.Start(testCtx(t), "fake-a"); err == nil {
		t.Fatal("first life crashes during the handshake")
	}
	r := m.Execute(testCtx(t), ins("fake-a", "system.ping", 0)) // Go restarts it, second life behaves
	if r.Err != nil || r.Response == nil || r.Response.Data["pong"] != true {
		t.Fatalf("restart failed: %+v", r)
	}
	if st := m.Status()[0]; st.Restarts < 1 || st.State != engine_manager.StateReady {
		t.Fatalf("%+v", st)
	}
}

func TestRestartLimitStopsACrashLoop(t *testing.T) {
	reg := testRegistry(t)
	e := newFake(t, reg, "fake-a", "bad_response", nil)
	e2 := engine_manager.NewProcessEngine(func() contracts.Manifest {
		mf := fakeManifest(t, "fake-a", "normal", nil)
		mf.Command = []string{"/bin/false"} // exits at once, every time
		return mf
	}(), t.TempDir(), discard(), reg.ParseResponse)
	_ = e
	m := newManager(t, reg, e2)
	var last *contracts.Error
	for i := 0; i < 8; i++ {
		last = m.Execute(testCtx(t), ins("fake-a", "system.ping", 0)).Err
		if last == nil {
			t.Fatal("a crash-looping engine can never succeed")
		}
	}
	if !strings.Contains(last.Message, "restart limit") {
		t.Fatalf("the restart limit must stop endless restarts, got %q", last.Message)
	}
}

func TestStopKillsAnEngineThatIgnoresShutdown(t *testing.T) {
	reg := testRegistry(t)
	e := newFake(t, reg, "fake-a", "ignore_shutdown", nil)
	m := newManager(t, reg, e)
	if err := m.Start(testCtx(t), "fake-a"); err != nil {
		t.Fatal(err)
	}
	t0 := time.Now()
	if err := m.Stop(testCtx(t), "fake-a"); err != nil {
		t.Fatal(err)
	}
	if e.Alive() || time.Since(t0) > 8*time.Second {
		t.Fatalf("stubborn engine must be killed (alive=%v after %v)", e.Alive(), time.Since(t0))
	}
}

func TestEngineEnvironmentIsAllowListed(t *testing.T) {
	t.Setenv("GEMINI_API_KEY_1", "AIza-must-not-leak-0123456789")
	t.Setenv("HYBRID_SECRET_KEY", "must-not-leak")
	reg := testRegistry(t)
	mf := fakeManifest(t, "fake-a", "normal", nil)
	mf.EnvPassthrough = nil
	mf.Command = []string{"python3", "-c", "import os,sys,json\nl=sys.stdin.readline()\nsys.stdout.write(json.dumps({'protocol_version':'2','request_id':json.loads(l)['request_id'],'engine':{'name':'fake-a','version':'0.0.1','language':'python'},'ok':True,'status':'succeeded','data':{'env':sorted(os.environ)},'error':None})+'\\n')\nsys.stdout.flush()\nfor l in sys.stdin: pass"}
	e := engine_manager.NewProcessEngine(mf, t.TempDir(), discard(), reg.ParseResponse)
	if err := e.Start(testCtx(t)); err != nil {
		t.Fatal(err)
	}
	defer e.Stop(context.Background())
	resp, cerr := e.Call(testCtx(t), contracts.Request{ProtocolVersion: "2", RequestID: "req-envcheck1", TaskID: "task-envcheck1", Operation: "system.ping"})
	if cerr != nil {
		t.Fatal(cerr)
	}
	for _, v := range resp.Data["env"].([]any) {
		if strings.HasPrefix(v.(string), "GEMINI_") || strings.HasPrefix(v.(string), "HYBRID_") {
			t.Fatalf("secret environment variable %v reached an engine that did not ask for it", v)
		}
	}
}

// Regression: cmd.Wait closes the stdout pipe, so reading it concurrently made a crashed engine sometimes look like an
// "invalid response" (a read error) instead of a crash. The process reaper now waits for the pipe readers first. This is timing
// dependent, so the scenario is repeated; with the old code it failed within a few dozen iterations.
func TestACrashIsAlwaysReportedAsACrash(t *testing.T) {
	reg := testRegistry(t)
	for i := 0; i < 80; i++ {
		e := newFake(t, reg, "fake-a", "crash_on_health", nil)
		if err := e.Start(testCtx(t)); err != nil {
			t.Fatal(err)
		}
		_, cerr := e.Call(testCtx(t), contracts.Request{ProtocolVersion: "2", RequestID: contracts.NewID("req-"), TaskID: contracts.NewID("task-"), Operation: "system.health"})
		if cerr == nil || cerr.Code != contracts.ErrEngineCrashed {
			t.Fatalf("iteration %d: an engine that died without answering must be reported as %s, got %v", i, contracts.ErrEngineCrashed, cerr)
		}
		_ = e.Stop(testCtx(t))
	}
}

// An engine that answers and exits straight away must not lose its answer.
func TestAnswerWrittenJustBeforeExitIsNeverLost(t *testing.T) {
	reg := testRegistry(t)
	for i := 0; i < 30; i++ {
		e := newFake(t, reg, "fake-a", "answer_then_exit", nil)
		if err := e.Start(testCtx(t)); err != nil {
			t.Fatal(err)
		}
		resp, cerr := e.Call(testCtx(t), contracts.Request{ProtocolVersion: "2", RequestID: contracts.NewID("req-"), TaskID: contracts.NewID("task-"), Operation: "system.health"})
		if cerr != nil || resp == nil || resp.Data["state"] != "ready" {
			t.Fatalf("iteration %d: the engine's last answer was lost: %v", i, cerr)
		}
		_ = e.Stop(testCtx(t))
	}
}

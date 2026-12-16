package tests

import (
	"os"
	"path/filepath"
	"testing"

	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
	"hybridquestionmaker/orchestrator/internal/scheduler"
)

// These tests start the four REAL engines (Python, Rust, C++, Java) as child processes. Build them first
// (deployment/build-engines.sh). With HQM_REQUIRE_ENGINES=1 a missing build is a failure instead of a skip.

var realEngineNames = []string{"gemini-engine", "answer-verification-rust", "answer-verification-cpp", "question-export"}

func realManager(t *testing.T) *engine_manager.Manager {
	t.Helper()
	reg := testRegistry(t)
	m := engine_manager.New(reg, discard())
	problems := m.Discover(filepath.Join(repoRoot(), "engines"))
	if len(problems) > 0 {
		t.Fatalf("engine manifests rejected: %+v", problems)
	}
	if missing := m.Missing(realEngineNames); len(missing) > 0 {
		t.Fatalf("engines not discovered: %v", missing)
	}
	for _, rel := range []string{"rust/answer-verification/target/release/hqm-answer-verification-rust", "cpp/answer-verification/build/hqm_answer_verification_cpp", "java/question-export/build/classes/hqm/questionexport/Main.class"} {
		if _, err := os.Stat(filepath.Join(repoRoot(), "engines", rel)); err != nil {
			if os.Getenv("HQM_REQUIRE_ENGINES") == "1" {
				t.Fatalf("engine build output missing: %s", rel)
			}
			t.Skipf("engine not built: %s", rel)
		}
	}
	t.Cleanup(func() { m.StopAll(testCtx(t)) })
	return m
}

func TestRealEnginesStartReportHealthAndStop(t *testing.T) {
	t.Setenv("GEMINI_API_KEY_1", "AIzaFAKE-KEY-FOR-TESTING-0123456789abcdef")
	t.Setenv("GEMINI_API_KEY_2", "AIzaFAKE-KEY-2-FOR-TESTING-0123456789abc")
	t.Setenv("AI_GEMINI_DEFAULT_MODEL", "gemini-test-model")
	m := realManager(t)
	if failed := m.StartAll(testCtx(t)); len(failed) > 0 {
		t.Fatalf("engines failed to start: %v", failed)
	}
	m.CheckAll(testCtx(t))
	langs := map[string]string{}
	for _, st := range m.Status() {
		if st.State != engine_manager.StateReady || !st.Alive || st.Health == nil || st.Health.Error != nil {
			t.Errorf("%s is not healthy: %+v", st.Name, st)
		}
		langs[st.Name] = st.Language
		if st.RSSKB <= 0 {
			t.Errorf("%s: resource monitoring returned nothing", st.Name)
		}
	}
	want := map[string]string{"gemini-engine": "python", "answer-verification-rust": "rust", "answer-verification-cpp": "cpp", "question-export": "java"}
	for n, l := range want {
		if langs[n] != l {
			t.Errorf("%s should be %s, is %q", n, l, langs[n])
		}
	}
	if len(m.RequiredReady(realEngineNames)) != 0 {
		t.Fatal("all four engines must be ready")
	}
	// the Gemini settings were LOADED by the Python engine, no request was made, and no key is revealed
	for _, st := range m.Status() {
		if st.Name != "gemini-engine" {
			continue
		}
		g := st.Health.Details["gemini"].(map[string]any)
		if g["configured"] != true || g["key_count"] != float64(2) || g["default_model"] != "gemini-test-model" || g["api_requests_made"] != float64(0) || g["key_slots"] == nil {
			t.Errorf("gemini details: %v", g)
		}
	}
	for _, st := range m.Status() {
		if b, _ := jsonString(st); contains(b, "AIzaFAKE") {
			t.Fatal("a Gemini key leaked into engine status")
		}
	}
	m.StopAll(testCtx(t))
	for _, st := range m.Status() {
		if st.Alive || st.State != engine_manager.StateStopped {
			t.Errorf("%s did not stop: %+v", st.Name, st)
		}
	}
}

func TestRealEnginesRefuseUndeclaredOperations(t *testing.T) {
	m := realManager(t)
	m.StartAll(testCtx(t))
	s := scheduler.New(m, 2, discard())
	for _, n := range realEngineNames {
		for _, op := range []string{"system.ping", "system.health", "system.describe"} {
			task := s.Submit(testCtx(t), "t", scheduler.Spec{Engine: n, Operation: op})
			if task.Status != scheduler.Succeeded {
				t.Errorf("%s %s: %+v", n, op, task)
			}
		}
		// the scheduler refuses business operations before the engine is contacted ...
		if task := s.Submit(testCtx(t), "t", scheduler.Spec{Engine: n, Operation: "gemini.generate_questions"}); task.Status != scheduler.Rejected || task.Error.Code != contracts.ErrPhaseBoundary {
			t.Errorf("%s: %+v", n, task)
		}
		// ... and even a direct instruction is refused by the Manager (the engine does not declare it) and by the engine itself
		r := m.Execute(testCtx(t), engine_manager.Instruction{TaskID: contracts.NewID("task-"), Engine: n, Operation: "export.questions"})
		if r.Err == nil || r.Err.Code != contracts.ErrUnsupportedOp {
			t.Errorf("%s: %+v", n, r)
		}
	}
}

func TestRealEnginesSurviveAKill(t *testing.T) {
	m := realManager(t)
	m.StartAll(testCtx(t))
	st := m.Status()
	var pid int
	for _, s := range st {
		if s.Name == "answer-verification-rust" {
			pid = s.PID
		}
	}
	p, err := os.FindProcess(pid)
	if err != nil || p.Kill() != nil {
		t.Fatal("cannot kill the engine process for the test")
	}
	rep, _ := m.CheckHealth(testCtx(t), "answer-verification-rust")
	if rep.Error == nil { // the process may not have been reaped yet; one more look
		rep, _ = m.CheckHealth(testCtx(t), "answer-verification-rust")
	}
	if rep.Error == nil || rep.State != engine_manager.StateUnavailable {
		t.Fatalf("a killed engine must be reported as unavailable: %+v", rep)
	}
	s := scheduler.New(m, 3, discard())
	if task := s.Submit(testCtx(t), "t", scheduler.Spec{Engine: "answer-verification-rust", Operation: "system.ping"}); task.Status != scheduler.Succeeded {
		t.Fatalf("Go restarts a dead engine: %+v", task)
	}
}

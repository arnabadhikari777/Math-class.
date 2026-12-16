package tests

import (
	"context"
	"sync"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
	"hybridquestionmaker/orchestrator/internal/scheduler"
)

// scriptedExecutor lets a test decide exactly what every attempt returns.
type scriptedExecutor struct {
	mu       sync.Mutex
	calls    []engine_manager.Instruction
	results  []engine_manager.Result
	manifest map[string]contracts.Manifest
}

func newScripted(results ...engine_manager.Result) *scriptedExecutor {
	ops := []string{"system.ping", "system.health", "system.describe", "system.shutdown"}
	mk := func(n string) contracts.Manifest { return contracts.Manifest{Name: n, Operations: ops} }
	return &scriptedExecutor{results: results, manifest: map[string]contracts.Manifest{"eng-a": mk("eng-a"), "eng-b": mk("eng-b")}}
}

func (s *scriptedExecutor) Execute(_ context.Context, in engine_manager.Instruction) engine_manager.Result {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.calls = append(s.calls, in)
	i := len(s.calls) - 1
	if i >= len(s.results) {
		i = len(s.results) - 1
	}
	return s.results[i]
}
func (s *scriptedExecutor) Manifest(n string) (contracts.Manifest, bool) {
	m, ok := s.manifest[n]
	return m, ok
}
func (s *scriptedExecutor) Names() []string { return []string{"eng-a", "eng-b"} }
func (s *scriptedExecutor) count() int      { s.mu.Lock(); defer s.mu.Unlock(); return len(s.calls) }

var okResult = engine_manager.Result{Response: &contracts.Response{OK: true, Data: map[string]any{"pong": true}}}

func failing(code string, retryable bool) engine_manager.Result {
	return engine_manager.Result{Err: contracts.NewError(code, "boom", retryable)}
}

func TestSchedulerRejectsEveryBusinessOperationBeforeAnyEngineIsContacted(t *testing.T) {
	ex := newScripted(okResult)
	s := scheduler.New(ex, 3, discard())
	for _, op := range []string{"gemini.generate_questions", "gemini.generate", "verify.answer", "verification.run", "export.questions", "question.sort",
		"question.classify", "review.approve", "bank.import", "ocr.read", "pdf.extract", "system.shutdown", "system.reboot"} {
		task := s.Submit(testCtx(t), "teacher", scheduler.Spec{Engine: "eng-a", Operation: op})
		if task.Status != scheduler.Rejected || task.Error == nil || task.Error.Code != contracts.ErrPhaseBoundary {
			t.Errorf("%s: %+v", op, task)
		}
	}
	if ex.count() != 0 {
		t.Fatalf("an engine was contacted %d times for operations that are outside Phase 1", ex.count())
	}
}

func TestSchedulerAssignment(t *testing.T) {
	ex := newScripted(okResult)
	s := scheduler.New(ex, 1, discard())
	if task := s.Submit(testCtx(t), "t", scheduler.Spec{Operation: "system.ping"}); task.Status != scheduler.Rejected || task.Error.Code != contracts.ErrTaskRejected {
		t.Errorf("several engines declare system.ping: the caller must name one: %+v", task)
	}
	if task := s.Submit(testCtx(t), "t", scheduler.Spec{Engine: "nobody", Operation: "system.ping"}); task.Status != scheduler.Rejected {
		t.Errorf("unknown engine: %+v", task)
	}
	task := s.Submit(testCtx(t), "t", scheduler.Spec{Engine: "eng-b", Operation: "system.ping"})
	if task.Status != scheduler.Succeeded || task.Engine != "eng-b" || task.Attempts != 1 || task.Result["pong"] != true {
		t.Fatalf("%+v", task)
	}
	if ex.calls[0].Engine != "eng-b" || ex.calls[0].TaskID != task.ID {
		t.Errorf("Go decides which engine runs the instruction: %+v", ex.calls[0])
	}
	if bad := s.Submit(testCtx(t), "t", scheduler.Spec{Engine: "eng-a", Operation: "Not A Name"}); bad.Status != scheduler.Rejected || bad.Error.Code != contracts.ErrInvalidRequest {
		t.Errorf("%+v", bad)
	}
}

func TestSchedulerRetriesOnlyRetryableFailures(t *testing.T) {
	ex := newScripted(failing(contracts.ErrEngineTimeout, true), failing(contracts.ErrEngineCrashed, true), okResult)
	s := scheduler.New(ex, 3, discard())
	task := s.Submit(testCtx(t), "t", scheduler.Spec{Engine: "eng-a", Operation: "system.ping"})
	if task.Status != scheduler.Succeeded || task.Attempts != 3 || ex.count() != 3 {
		t.Fatalf("%+v calls=%d", task, ex.count())
	}

	ex = newScripted(failing(contracts.ErrInvalidResponse, false), okResult)
	s = scheduler.New(ex, 3, discard())
	task = s.Submit(testCtx(t), "t", scheduler.Spec{Engine: "eng-a", Operation: "system.ping"})
	if task.Status != scheduler.Failed || task.Attempts != 1 || task.Error.Code != contracts.ErrInvalidResponse {
		t.Fatalf("a non-retryable failure must not be retried: %+v", task)
	}

	ex = newScripted(failing(contracts.ErrEngineTimeout, true))
	s = scheduler.New(ex, 3, discard())
	task = s.Submit(testCtx(t), "t", scheduler.Spec{Engine: "eng-a", Operation: "system.ping"})
	if task.Status != scheduler.Failed || task.Attempts != 3 || ex.count() != 3 {
		t.Fatalf("retries must be bounded by the configured maximum: %+v", task)
	}
}

func TestSchedulerStopsRetryingWhenCancelled(t *testing.T) {
	ex := newScripted(failing(contracts.ErrEngineTimeout, true))
	s := scheduler.New(ex, 10, discard())
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Millisecond)
	defer cancel()
	task := s.Submit(ctx, "t", scheduler.Spec{Engine: "eng-a", Operation: "system.ping"})
	if task.Status != scheduler.Failed || ex.count() >= 10 {
		t.Fatalf("%+v calls=%d", task, ex.count())
	}
}

func TestSchedulerHistoryIsPrivatePerOwner(t *testing.T) {
	s := scheduler.New(newScripted(okResult), 1, discard())
	a := s.Submit(testCtx(t), "alice", scheduler.Spec{Engine: "eng-a", Operation: "system.ping"})
	s.Submit(testCtx(t), "bob", scheduler.Spec{Engine: "eng-a", Operation: "system.ping"})
	if _, ok := s.Get("bob", a.ID); ok {
		t.Error("bob must not see alice's task")
	}
	if got, ok := s.Get("alice", a.ID); !ok || got.ID != a.ID {
		t.Error("alice must see her task")
	}
	if len(s.List("alice")) != 1 || len(s.List("bob")) != 1 {
		t.Error("lists are per owner")
	}
}

func TestSchedulerWithRealManagerAndFakeEngines(t *testing.T) {
	reg := testRegistry(t)
	m := newManager(t, reg, newFake(t, reg, "fake-a", "normal", nil), newFake(t, reg, "fake-b", "normal", nil))
	m.StartAll(testCtx(t))
	s := scheduler.New(m, 3, discard())
	task := s.Submit(testCtx(t), "t", scheduler.Spec{Engine: "fake-b", Operation: "system.health"})
	if task.Status != scheduler.Succeeded || task.Result["state"] != "ready" {
		t.Fatalf("%+v", task)
	}
}

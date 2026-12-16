// Package scheduler decides WHAT may run, on WHICH engine, and how failures are retried. It is the only caller of
// Engine Manager's Execute for tasks. Engines never schedule anything.
//
// Policy: the public task endpoint (Submit) schedules only the system.* operations (ping, health, describe). The Phase 2
// business operations (question.generate, answer.verify) are scheduled only by the orchestrator's own workflows through Run.
// Everything else (export, OCR ...) is rejected with the error code phase_boundary before an engine is even contacted.
package scheduler

import (
	"context"
	"log/slog"
	"sort"
	"strings"
	"sync"
	"time"

	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
)

type Status string

const (
	Queued    Status = "queued"
	Running   Status = "running"
	Succeeded Status = "succeeded"
	Failed    Status = "failed"
	Rejected  Status = "rejected" // refused by policy / assignment before any engine was contacted
)

const (
	historySize            = 100
	maxParallel            = 8
	backoffBase            = 50 * time.Millisecond
	maxParamsBytes         = 16 << 10
	maxWorkflowParamsBytes = 96 << 10
)

// Spec is a request to run one operation. Engine may be empty when exactly one engine declares the operation.
type Spec struct {
	Engine    string
	Operation string
	Params    map[string]any
	Timeout   time.Duration
}

// Task is the record of one scheduled operation.
type Task struct {
	ID         string           `json:"id"`
	Owner      string           `json:"owner"`
	Engine     string           `json:"engine,omitempty"`
	Operation  string           `json:"operation"`
	Status     Status           `json:"status"`
	Attempts   int              `json:"attempts"`
	CreatedAt  time.Time        `json:"created_at"`
	StartedAt  *time.Time       `json:"started_at,omitempty"`
	FinishedAt *time.Time       `json:"finished_at,omitempty"`
	DurationMS float64          `json:"duration_ms"`
	Result     map[string]any   `json:"result,omitempty"`
	Error      *contracts.Error `json:"error,omitempty"`
}

// Executor is what the Scheduler needs from the Engine Manager (an interface so tests can inject failures).
type Executor interface {
	Execute(ctx context.Context, ins engine_manager.Instruction) engine_manager.Result
	Manifest(name string) (contracts.Manifest, bool)
	Names() []string
}

type Scheduler struct {
	exec    Executor
	retries int
	log     *slog.Logger
	sem     chan struct{}

	mu      sync.Mutex
	history []*Task // newest last
}

// New creates a scheduler. retries is the maximum number of attempts for retryable failures (>= 1).
func New(exec Executor, retries int, log *slog.Logger) *Scheduler {
	if retries < 1 {
		retries = 1
	}
	return &Scheduler{exec: exec, retries: retries, log: log.With("component", "scheduler"), sem: make(chan struct{}, maxParallel)}
}

// Check applies the Phase 1 policy to an operation name.
func Check(op string) *contracts.Error {
	if !contracts.InList(contracts.Phase1Operations, op) {
		e := contracts.NewError(contracts.ErrPhaseBoundary, "operation "+op+" is not available in Phase 1", false)
		e.Details = map[string]any{"allowed_operations": contracts.Phase1Operations}
		return e
	}
	return nil
}

// CheckWorkflow applies the policy of orchestrator workflows: system operations plus the Phase 2 business operations.
func CheckWorkflow(op string) *contracts.Error {
	if contracts.InList(contracts.WorkflowOperations, op) {
		return nil
	}
	return Check(op)
}

// Assign picks the engine for a spec. Go - never the engine and never the caller's guess - decides: the named engine must
// exist and declare the operation; without a name, exactly one engine must declare it.
func (s *Scheduler) Assign(spec Spec) (string, *contracts.Error) {
	if spec.Engine != "" {
		m, ok := s.exec.Manifest(spec.Engine)
		if !ok {
			return "", contracts.NewError(contracts.ErrTaskRejected, "unknown engine", false)
		}
		if !m.Supports(spec.Operation) {
			return "", contracts.NewError(contracts.ErrUnsupportedOp, "the engine does not declare this operation", false)
		}
		return spec.Engine, nil
	}
	var cands []string
	for _, n := range s.exec.Names() {
		if m, ok := s.exec.Manifest(n); ok && m.Supports(spec.Operation) {
			cands = append(cands, n)
		}
	}
	sort.Strings(cands)
	switch len(cands) {
	case 0:
		return "", contracts.NewError(contracts.ErrTaskRejected, "no engine declares this operation", false)
	case 1:
		return cands[0], nil
	}
	e := contracts.NewError(contracts.ErrTaskRejected, "several engines declare this operation: name the engine", false)
	e.Details = map[string]any{"candidates": cands}
	return "", e
}

// Submit schedules a task requested through the public API (Phase 1 policy: system operations only).
func (s *Scheduler) Submit(ctx context.Context, owner string, spec Spec) Task {
	return s.submit(ctx, owner, spec, Check, maxParamsBytes)
}

// Run schedules a task on behalf of an orchestrator workflow (generation, verification). Only Go code can call it.
func (s *Scheduler) Run(ctx context.Context, owner string, spec Spec) Task {
	return s.submit(ctx, owner, spec, CheckWorkflow, maxWorkflowParamsBytes)
}

// submit checks, assigns, executes (with retries) and records one task. It returns when the task is finished.
func (s *Scheduler) submit(ctx context.Context, owner string, spec Spec, check func(string) *contracts.Error, maxParams int) Task {
	t := &Task{ID: contracts.NewID("task-"), Owner: owner, Operation: spec.Operation, Engine: spec.Engine, Status: Queued, CreatedAt: time.Now().UTC()}
	s.remember(t)
	reject := func(e *contracts.Error) Task {
		now := time.Now().UTC()
		s.update(t, func() { t.Status, t.Error, t.FinishedAt = Rejected, e, &now })
		s.log.Warn("task rejected", "task_id", t.ID, "operation", spec.Operation, "engine", spec.Engine, "error_code", e.Code)
		return s.snapshot(t)
	}
	if !contracts.InList(contracts.Phase1Operations, spec.Operation) && !contracts.InList(contracts.WorkflowOperations, spec.Operation) && !validOpName(spec.Operation) {
		return reject(contracts.NewError(contracts.ErrInvalidRequest, "operation name is not valid", false))
	}
	if e := check(spec.Operation); e != nil {
		return reject(e)
	}
	if b := approxSize(spec.Params); b > maxParams {
		return reject(contracts.NewError(contracts.ErrInvalidRequest, "params are too large", false))
	}
	eng, aerr := s.Assign(spec)
	if aerr != nil {
		return reject(aerr)
	}
	s.update(t, func() { t.Engine = eng })

	select {
	case s.sem <- struct{}{}:
		defer func() { <-s.sem }()
	case <-ctx.Done():
		return reject(contracts.NewError(contracts.ErrCancelled, "request was cancelled while waiting", false))
	}
	started := time.Now().UTC()
	s.update(t, func() { t.Status, t.StartedAt = Running, &started })

	ins := engine_manager.Instruction{TaskID: t.ID, Engine: eng, Operation: spec.Operation, Params: spec.Params, Timeout: spec.Timeout}
	var res engine_manager.Result
	for attempt := 1; attempt <= s.retries; attempt++ {
		s.update(t, func() { t.Attempts = attempt })
		res = s.exec.Execute(ctx, ins)
		if res.Err == nil || !res.Err.Retryable || attempt == s.retries {
			break
		}
		s.log.Warn("task attempt failed, retrying", "task_id", t.ID, "engine", eng, "attempt", attempt, "error_code", res.Err.Code)
		select {
		case <-time.After(backoffBase << (attempt - 1)):
		case <-ctx.Done():
			res = engine_manager.Result{Err: contracts.NewError(contracts.ErrCancelled, "request was cancelled", false)}
			attempt = s.retries
		}
	}
	finished := time.Now().UTC()
	s.update(t, func() {
		t.FinishedAt = &finished
		t.DurationMS = float64(finished.Sub(started).Microseconds()) / 1000
		if res.Err != nil {
			t.Status, t.Error = Failed, res.Err
			return
		}
		t.Status = Succeeded
		if res.Response != nil {
			t.Result = res.Response.Data
		}
	})
	out := s.snapshot(t)
	s.log.Info("task finished", "task_id", t.ID, "engine", eng, "operation", spec.Operation, "status", string(out.Status), "attempts", out.Attempts, "duration_ms", out.DurationMS)
	return out
}

func validOpName(op string) bool {
	if op == "" || len(op) > 80 {
		return false
	}
	return strings.Contains(op, ".") && strings.ToLower(op) == op && !strings.ContainsAny(op, " /\\\"'")
}

func approxSize(m map[string]any) int {
	if m == nil {
		return 0
	}
	b, _ := jsonMarshal(m)
	return len(b)
}

// ---- history ---------------------------------------------------------------------------------------------------

func (s *Scheduler) remember(t *Task) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.history = append(s.history, t)
	if len(s.history) > historySize {
		s.history = s.history[len(s.history)-historySize:]
	}
}

func (s *Scheduler) update(t *Task, f func()) { s.mu.Lock(); f(); s.mu.Unlock() }

func (s *Scheduler) snapshot(t *Task) Task { s.mu.Lock(); defer s.mu.Unlock(); return *t }

// Get returns one task of the owner.
func (s *Scheduler) Get(owner, id string) (Task, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, t := range s.history {
		if t.ID == id && t.Owner == owner {
			return *t, true
		}
	}
	return Task{}, false
}

// List returns the owner's recent tasks, newest first.
func (s *Scheduler) List(owner string) []Task {
	s.mu.Lock()
	defer s.mu.Unlock()
	var out []Task
	for i := len(s.history) - 1; i >= 0; i-- {
		if s.history[i].Owner == owner {
			out = append(out, *s.history[i])
		}
	}
	return out
}

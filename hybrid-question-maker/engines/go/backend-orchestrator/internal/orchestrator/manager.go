// Package orchestrator coordinates engine calls: lookup, per-engine concurrency limits, timeouts and retries.
package orchestrator

import (
	"context"
	"errors"
	"fmt"
	"time"

	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/registry"
	"hybridquestionmaker/orchestrator/internal/runner"
)

var (
	ErrUnknownEngine        = errors.New("unknown engine")
	ErrUnsupportedOperation = errors.New("operation is not implemented by this engine")
)

type RetryPolicy struct {
	MaxAttempts int
	BaseDelay   time.Duration
	MaxDelay    time.Duration
}

var DefaultRetry = RetryPolicy{MaxAttempts: 3, BaseDelay: 200 * time.Millisecond, MaxDelay: 5 * time.Second}

type Spec struct {
	Engine    string
	Operation string
	Input     *contract.Input
	TimeoutMS int
	Owner     string
}

type Manager struct {
	reg     *registry.Registry
	store   jobs.Store
	policy  RetryPolicy
	sems    map[string]chan struct{}
	workDir string
}

func New(reg *registry.Registry, store jobs.Store, policy RetryPolicy) *Manager {
	if policy.MaxAttempts < 1 {
		policy.MaxAttempts = 1
	}
	m := &Manager{reg: reg, store: store, policy: policy, sems: map[string]chan struct{}{}}
	for _, e := range reg.List() {
		m.sems[e.Name] = make(chan struct{}, e.MaxConcurrency) // per-engine concurrency limit
	}
	return m
}

// SetWorkDir sets the directory exported to engines as HYBRID_WORK_DIR.
func (m *Manager) SetWorkDir(dir string)        { m.workDir = dir }
func (m *Manager) Registry() *registry.Registry { return m.reg }
func (m *Manager) Store() jobs.Store            { return m.store }

func (m *Manager) backoff(attempt int) time.Duration {
	d := m.policy.BaseDelay << (attempt - 1)
	if d > m.policy.MaxDelay || d <= 0 {
		d = m.policy.MaxDelay
	}
	return d
}

// Check validates that the engine exists and implements the operation.
func (m *Manager) Check(engine, operation string) error {
	eng, ok := m.reg.Get(engine)
	if !ok {
		return fmt.Errorf("%w: %s", ErrUnknownEngine, engine)
	}
	if !eng.Supports(operation) {
		return fmt.Errorf("%w: %s.%s", ErrUnsupportedOperation, engine, operation)
	}
	return nil
}

// Hooks lets a caller observe attempts (used by Run for job status and by pipelines for step records).
type Hooks struct {
	OnAttempt func(attempt int)
	OnRetry   func(attempt int, err *contract.Error)
}

type Result struct {
	Response *contract.Response // nil when the process itself failed
	Err      *contract.Error    // final failure (process-level or engine-reported); nil on success
	Attempts int
	Duration time.Duration
	Cancel   bool
}

// Exec runs one engine operation with concurrency limit, timeout and retry of retryable failures.
// It never touches job records; callers decide what to persist.
func (m *Manager) Exec(ctx context.Context, jobID string, spec Spec, h Hooks) Result {
	started := time.Now()
	res := Result{}
	done := func(r Result) Result { r.Duration = time.Since(started); return r }
	if err := m.Check(spec.Engine, spec.Operation); err != nil {
		code := "unknown_engine"
		if errors.Is(err, ErrUnsupportedOperation) {
			code = "unsupported_operation"
		}
		res.Err = &contract.Error{Code: code, Message: err.Error()}
		return done(res)
	}
	eng, _ := m.reg.Get(spec.Engine)
	select {
	case m.sems[spec.Engine] <- struct{}{}:
		defer func() { <-m.sems[spec.Engine] }()
	case <-ctx.Done():
		res.Cancel = true
		return done(res)
	}
	for attempt := 1; attempt <= m.policy.MaxAttempts; attempt++ {
		res.Attempts = attempt
		if h.OnAttempt != nil {
			h.OnAttempt(attempt)
		}
		req := contract.Request{ProtocolVersion: contract.ProtocolVersion, RequestID: contract.NewID("req-"), JobID: jobID, Operation: spec.Operation, Input: spec.Input}
		if spec.TimeoutMS > 0 {
			req.Limits = &contract.Limits{TimeoutMS: spec.TimeoutMS}
		}
		out := runner.RunWith(ctx, eng, req, runner.Options{WorkDir: m.workDir})
		var last *contract.Error
		switch {
		case out.Err != nil && out.Err.Code == "cancelled":
			res.Cancel = true
			return done(res)
		case out.Err != nil:
			last = out.Err
		case out.Response.Status == "succeeded":
			res.Response, res.Err = out.Response, nil // an earlier retryable failure no longer counts
			return done(res)
		default:
			res.Response, last = out.Response, out.Response.Error
		}
		res.Err = last
		if !last.Retryable || attempt == m.policy.MaxAttempts {
			return done(res)
		}
		if h.OnRetry != nil {
			h.OnRetry(attempt, last)
		}
		select {
		case <-time.After(m.backoff(attempt)):
		case <-ctx.Done():
			res.Cancel = true
			return done(res)
		}
	}
	return done(res)
}

// Run executes one single-operation job to completion and records it in the store (Phase 1.1 behaviour).
func (m *Manager) Run(ctx context.Context, spec Spec) (jobs.Job, *contract.Response, error) {
	if err := m.Check(spec.Engine, spec.Operation); err != nil {
		return jobs.Job{}, nil, err
	}
	job, err := m.store.Create(ctx, jobs.NewJob(spec.Engine, spec.Operation, spec.Owner))
	if err != nil {
		return jobs.Job{}, nil, err
	}
	finish := func(to jobs.Status, e *contract.Error, resp *contract.Response) (jobs.Job, *contract.Response, error) {
		j, _ := m.store.Transition(context.Background(), job.JobID, to, e)
		return j, resp, nil
	}
	res := m.Exec(ctx, job.JobID, spec, Hooks{
		OnAttempt: func(int) { _, _ = m.store.Transition(ctx, job.JobID, jobs.Running, nil) },
		OnRetry:   func(_ int, e *contract.Error) { _, _ = m.store.Transition(ctx, job.JobID, jobs.Retrying, e) },
	})
	switch {
	case res.Cancel:
		if res.Attempts == 0 { // never started: queued -> cancelled
			return finish(jobs.Cancelled, nil, nil)
		}
		return finish(jobs.Cancelled, nil, nil)
	case res.Err != nil:
		return finish(jobs.Failed, res.Err, res.Response)
	default:
		return finish(jobs.Succeeded, nil, res.Response)
	}
}

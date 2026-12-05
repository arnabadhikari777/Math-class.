// Package jobs holds the job record, its status state machine and the Store interface.
// Two implementations: Memory (tests, local dev) and Mongo (production, collection hqm_jobs).
package jobs

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"sync"
	"time"

	"hybridquestionmaker/orchestrator/internal/contract"
)

type Status string

const (
	Queued    Status = "queued"
	Running   Status = "running"
	Retrying  Status = "retrying"
	Succeeded Status = "succeeded"
	Failed    Status = "failed"
	Cancelled Status = "cancelled"
)

var transitions = map[Status][]Status{
	Queued:   {Running, Cancelled, Failed},
	Running:  {Succeeded, Failed, Retrying, Cancelled},
	Retrying: {Running, Failed, Cancelled},
}

func (s Status) Terminal() bool { return len(transitions[s]) == 0 }

// AllowedFrom lists the statuses from which `to` may be entered.
func AllowedFrom(to Status) []Status {
	var out []Status
	for from, tos := range transitions {
		for _, t := range tos {
			if t == to {
				out = append(out, from)
			}
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}

var (
	ErrNotFound          = errors.New("job not found")
	ErrIllegalTransition = errors.New("illegal job transition")
)

// Step is one engine call (or a local step) inside a pipeline job.
type Step struct {
	Name       string          `json:"name" bson:"name"`
	Engine     string          `json:"engine,omitempty" bson:"engine,omitempty"`
	Operation  string          `json:"operation,omitempty" bson:"operation,omitempty"`
	Page       int             `json:"page,omitempty" bson:"page,omitempty"`
	Status     string          `json:"status" bson:"status"` // pending | running | succeeded | failed | skipped
	Attempts   int             `json:"attempts,omitempty" bson:"attempts,omitempty"`
	Done       int             `json:"done,omitempty" bson:"done,omitempty"`   // work units finished (pages ...)
	Total      int             `json:"total,omitempty" bson:"total,omitempty"` // work units planned
	StartedAt  string          `json:"started_at,omitempty" bson:"started_at,omitempty"`
	FinishedAt string          `json:"finished_at,omitempty" bson:"finished_at,omitempty"`
	DurationMS float64         `json:"duration_ms,omitempty" bson:"duration_ms,omitempty"`
	Warnings   []string        `json:"warnings,omitempty" bson:"warnings,omitempty"`
	Error      *contract.Error `json:"error,omitempty" bson:"error,omitempty"`
}

type Progress struct {
	Percent int    `json:"percent" bson:"percent"`
	Stage   string `json:"stage" bson:"stage"`
	Steps   []Step `json:"steps,omitempty" bson:"steps,omitempty"`
}

// FileInfo describes an uploaded input (never its server path).
type FileInfo struct {
	Name      string `json:"name" bson:"name"`
	Kind      string `json:"kind" bson:"kind"` // pdf | image
	SizeBytes int64  `json:"size_bytes" bson:"size_bytes"`
	Path      string `json:"-" bson:"path"` // work-dir relative; internal only
}

// OutRef is a downloadable output (page image, crop, OCR json ...). Path stays internal.
type OutRef struct {
	ID        string `json:"id" bson:"id"`
	Kind      string `json:"kind" bson:"kind"`
	MediaType string `json:"media_type,omitempty" bson:"media_type,omitempty"`
	SizeBytes int64  `json:"size_bytes,omitempty" bson:"size_bytes,omitempty"`
	Page      int    `json:"page,omitempty" bson:"page,omitempty"`
	Path      string `json:"-" bson:"path"`
}

// Job JSON extends shared/contracts/job.schema.json additively (protocol/API stay v1).
type Job struct {
	JobID           string          `json:"job_id" bson:"_id"`
	Status          Status          `json:"status" bson:"status"`
	Engine          string          `json:"engine" bson:"engine"`
	Operation       string          `json:"operation" bson:"operation"`
	Attempts        int             `json:"attempts" bson:"attempts"`
	CreatedAt       string          `json:"created_at" bson:"created_at"`
	UpdatedAt       string          `json:"updated_at" bson:"updated_at"`
	Error           *contract.Error `json:"error,omitempty" bson:"error,omitempty"`
	Pipeline        string          `json:"pipeline,omitempty" bson:"pipeline,omitempty"`
	Progress        *Progress       `json:"progress,omitempty" bson:"progress,omitempty"`
	Files           []FileInfo      `json:"files,omitempty" bson:"files,omitempty"`
	OutputRefs      []OutRef        `json:"output_refs,omitempty" bson:"output_refs,omitempty"`
	Result          map[string]any  `json:"result,omitempty" bson:"result,omitempty"` // small summary / single-op data
	ResultPath      string          `json:"-" bson:"result_path,omitempty"`           // structured_content.json (work-dir relative)
	Warnings        []string        `json:"warnings,omitempty" bson:"warnings,omitempty"`
	CancelRequested bool            `json:"cancel_requested,omitempty" bson:"cancel_requested,omitempty"`
	RetryOf         string          `json:"retry_of,omitempty" bson:"retry_of,omitempty"`
	Options         map[string]any  `json:"options,omitempty" bson:"options,omitempty"`
	Owner           string          `json:"-" bson:"owner"`
}

// Update carries the optional mutable fields; nil means "leave unchanged".
type Update struct {
	Progress   *Progress
	OutputRefs *[]OutRef
	Result     map[string]any
	ResultPath *string
	Warnings   *[]string
}

type Store interface {
	Create(ctx context.Context, j Job) (Job, error)
	Get(ctx context.Context, id string) (Job, error)
	Transition(ctx context.Context, id string, to Status, jobErr *contract.Error) (Job, error)
	Update(ctx context.Context, id string, u Update) error
	RequestCancel(ctx context.Context, id string) (Job, error)
	List(ctx context.Context, owner string, all bool, limit int) ([]Job, error)
	// FailInterrupted marks non-terminal jobs whose last update (heartbeat) is older than staleBefore (RFC3339) as failed.
	// Used at startup: jobs run in-process only, so a job nobody has touched for a while belongs to a dead instance, while
	// a job of a still-running instance (rolling deploy) keeps its fresh heartbeat and is left alone.
	FailInterrupted(ctx context.Context, staleBefore string) (int, error)
	// Expired returns terminal jobs last updated before the cutoff (RFC3339) for work-dir cleanup.
	Expired(ctx context.Context, cutoff string, limit int) ([]Job, error)
	Ping(ctx context.Context) error
}

func Now() string { return time.Now().UTC().Format(time.RFC3339) }

// NewJob builds a queued job record with a fresh id.
func NewJob(engine, operation, owner string) Job {
	return Job{JobID: contract.NewID("job-"), Status: Queued, Engine: engine, Operation: operation, CreatedAt: Now(), UpdatedAt: Now(), Owner: owner}
}

// ---- in-memory store ---------------------------------------------------------------------------

type Memory struct {
	mu   sync.Mutex
	jobs map[string]*Job
}

func NewMemory() *Memory { return &Memory{jobs: map[string]*Job{}} }

// NewStore is the Phase 1.1 constructor name, kept for compatibility.
func NewStore() *Memory { return NewMemory() }

func clone(j *Job) Job { c := *j; return c }

func (m *Memory) Create(_ context.Context, j Job) (Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	if j.JobID == "" {
		j.JobID = contract.NewID("job-")
	}
	if j.CreatedAt == "" {
		j.CreatedAt, j.UpdatedAt = Now(), Now()
	}
	if j.Status == "" {
		j.Status = Queued
	}
	if _, dup := m.jobs[j.JobID]; dup {
		return Job{}, fmt.Errorf("duplicate job id %s", j.JobID)
	}
	m.jobs[j.JobID] = &j
	return clone(&j), nil
}

func (m *Memory) Get(_ context.Context, id string) (Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	j, ok := m.jobs[id]
	if !ok {
		return Job{}, ErrNotFound
	}
	return clone(j), nil
}

func (m *Memory) Transition(_ context.Context, id string, to Status, jobErr *contract.Error) (Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	j, ok := m.jobs[id]
	if !ok {
		return Job{}, ErrNotFound
	}
	allowed := false
	for _, t := range transitions[j.Status] {
		if t == to {
			allowed = true
		}
	}
	if !allowed {
		return clone(j), fmt.Errorf("%w: %s -> %s", ErrIllegalTransition, j.Status, to)
	}
	j.Status, j.UpdatedAt, j.Error = to, Now(), jobErr
	if to == Running {
		j.Attempts++
	}
	return clone(j), nil
}

func (m *Memory) Update(_ context.Context, id string, u Update) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	j, ok := m.jobs[id]
	if !ok {
		return ErrNotFound
	}
	if u.Progress != nil {
		p := *u.Progress
		p.Steps = append([]Step(nil), u.Progress.Steps...)
		j.Progress = &p
	}
	if u.OutputRefs != nil {
		j.OutputRefs = append([]OutRef(nil), (*u.OutputRefs)...)
	}
	if u.Result != nil {
		j.Result = u.Result
	}
	if u.ResultPath != nil {
		j.ResultPath = *u.ResultPath
	}
	if u.Warnings != nil {
		j.Warnings = append([]string(nil), (*u.Warnings)...)
	}
	j.UpdatedAt = Now()
	return nil
}

func (m *Memory) RequestCancel(_ context.Context, id string) (Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	j, ok := m.jobs[id]
	if !ok {
		return Job{}, ErrNotFound
	}
	if !j.Status.Terminal() {
		j.CancelRequested, j.UpdatedAt = true, Now()
	}
	return clone(j), nil
}

func (m *Memory) List(_ context.Context, owner string, all bool, limit int) ([]Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Job
	for _, j := range m.jobs {
		if all || j.Owner == owner {
			out = append(out, clone(j))
		}
	}
	sort.Slice(out, func(a, b int) bool {
		return out[a].CreatedAt > out[b].CreatedAt || (out[a].CreatedAt == out[b].CreatedAt && out[a].JobID > out[b].JobID)
	})
	if limit > 0 && len(out) > limit {
		out = out[:limit]
	}
	return out, nil
}

func (m *Memory) FailInterrupted(_ context.Context, staleBefore string) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	n := 0
	for _, j := range m.jobs {
		if !j.Status.Terminal() && j.UpdatedAt < staleBefore {
			j.Status, j.UpdatedAt = Failed, Now()
			j.Error = &contract.Error{Code: "interrupted", Message: "The service restarted while this job was running", Retryable: true}
			n++
		}
	}
	return n, nil
}

func (m *Memory) Expired(_ context.Context, cutoff string, limit int) ([]Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Job
	for _, j := range m.jobs {
		if j.Status.Terminal() && j.UpdatedAt < cutoff {
			out = append(out, clone(j))
		}
	}
	if limit > 0 && len(out) > limit {
		out = out[:limit]
	}
	return out, nil
}

func (m *Memory) Ping(context.Context) error { return nil }

// Delete removes a job record (cleanup helper; not part of the Store interface).
func (m *Memory) Delete(id string) { m.mu.Lock(); delete(m.jobs, id); m.mu.Unlock() }

// Package service runs jobs in the background: worker slots, pipelines A-D, progress, cancellation, results.
package service

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"strings"
	"sync"
	"time"

	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
	"hybridquestionmaker/orchestrator/internal/questions"
	"hybridquestionmaker/orchestrator/internal/workspace"
)

// HeartbeatInterval is how often a running job touches its record; StaleAfter must stay well above it.
const (
	HeartbeatInterval = 20 * time.Second
	StaleAfter        = 3 * time.Minute
)

type Config struct {
	MaxJobs     int           // concurrently running jobs (others wait in "queued")
	PageWorkers int           // pages processed in parallel inside one job
	JobTimeout  time.Duration // hard limit for one job
}

type Service struct {
	mgr     *orchestrator.Manager
	store   jobs.Store
	qs      questions.Store
	ws      *workspace.Workspace
	cfg     Config
	log     *slog.Logger
	slots   chan struct{}
	baseCtx context.Context
	stop    context.CancelFunc
	wg      sync.WaitGroup
	mu      sync.Mutex
	cancels map[string]context.CancelFunc
}

func New(mgr *orchestrator.Manager, store jobs.Store, ws *workspace.Workspace, cfg Config, log *slog.Logger) *Service {
	if cfg.MaxJobs < 1 {
		cfg.MaxJobs = 2
	}
	if cfg.PageWorkers < 1 {
		cfg.PageWorkers = 2
	}
	if cfg.JobTimeout <= 0 {
		cfg.JobTimeout = 30 * time.Minute
	}
	if log == nil {
		log = slog.Default()
	}
	base, stop := context.WithCancel(context.Background())
	return &Service{mgr: mgr, store: store, ws: ws, cfg: cfg, log: log, slots: make(chan struct{}, cfg.MaxJobs),
		baseCtx: base, stop: stop, cancels: map[string]context.CancelFunc{}}
}

func (s *Service) Manager() *orchestrator.Manager  { return s.mgr }
func (s *Service) Workspace() *workspace.Workspace { return s.ws }

// Shutdown cancels running jobs and waits (bounded by ctx) for the goroutines to finish.
func (s *Service) Shutdown(ctx context.Context) {
	s.stop()
	done := make(chan struct{})
	go func() { s.wg.Wait(); close(done) }()
	select {
	case <-done:
	case <-ctx.Done():
	}
}

// WaitIdle blocks until no job goroutine is running (tests).
func (s *Service) WaitIdle() { s.wg.Wait() }

// Cancel requests cancellation. Queued and running jobs of this instance stop; finished jobs are returned unchanged.
func (s *Service) Cancel(ctx context.Context, id string) (jobs.Job, error) {
	j, err := s.store.RequestCancel(ctx, id)
	if err != nil {
		return j, err
	}
	s.mu.Lock()
	cancel := s.cancels[id]
	s.mu.Unlock()
	if cancel != nil {
		cancel()
	}
	return j, nil
}

type work func(ctx context.Context, r *run) (*contract.Error, error)

// start launches the background goroutine for an already-created queued job.
func (s *Service) start(job jobs.Job, fn work, opts Options, contentPath string) {
	ctx, cancel := context.WithTimeout(s.baseCtx, s.cfg.JobTimeout)
	s.mu.Lock()
	s.cancels[job.JobID] = cancel
	s.mu.Unlock()
	s.wg.Add(1)
	go func() {
		defer s.wg.Done()
		defer func() {
			cancel()
			s.mu.Lock()
			delete(s.cancels, job.JobID)
			s.mu.Unlock()
		}()
		bg := context.Background()
		select {
		case s.slots <- struct{}{}:
			defer func() { <-s.slots }()
		case <-ctx.Done():
			_, _ = s.store.Transition(bg, job.JobID, jobs.Cancelled, nil)
			return
		}
		if cur, err := s.store.Get(bg, job.JobID); err == nil && cur.CancelRequested {
			_, _ = s.store.Transition(bg, job.JobID, jobs.Cancelled, nil)
			return
		}
		if _, err := s.store.Transition(bg, job.JobID, jobs.Running, nil); err != nil {
			s.log.Warn("job could not start", "job_id", job.JobID, "error", err.Error())
			return
		}
		hb := time.NewTicker(HeartbeatInterval) // keeps updated_at fresh so other instances never mistake this job for an orphan
		defer hb.Stop()
		go func() {
			for {
				select {
				case <-hb.C:
					hctx, hcancel := context.WithTimeout(context.Background(), 5*time.Second)
					_ = s.store.Update(hctx, job.JobID, jobs.Update{})
					hcancel()
				case <-ctx.Done():
					return
				}
			}
		}()
		r := &run{s: s, job: job, opts: opts, contentPath: contentPath, ctx: ctx, log: s.log.With("job_id", job.JobID)}
		r.log.Info("job started", "pipeline", job.Pipeline, "engine", job.Engine, "operation", job.Operation)
		jerr, err := s.safeRun(ctx, r, fn)
		switch {
		case ctx.Err() != nil && errorsIsCancel(ctx):
			_, _ = s.store.Transition(bg, job.JobID, jobs.Cancelled, nil)
			r.log.Info("job cancelled")
		case ctx.Err() != nil:
			_, _ = s.store.Transition(bg, job.JobID, jobs.Failed, &contract.Error{Code: "job_timeout", Message: "The job exceeded its time limit", Retryable: true})
			r.log.Warn("job timed out")
		case err != nil:
			_, _ = s.store.Transition(bg, job.JobID, jobs.Failed, &contract.Error{Code: "internal_error", Message: "The job failed unexpectedly", Retryable: true})
			r.log.Error("job crashed", "error", err.Error())
		case jerr != nil:
			_, _ = s.store.Transition(bg, job.JobID, jobs.Failed, jerr)
			r.log.Warn("job failed", "code", jerr.Code)
		default:
			_, _ = s.store.Transition(bg, job.JobID, jobs.Succeeded, nil)
			r.log.Info("job succeeded")
		}
	}()
}

func errorsIsCancel(ctx context.Context) bool { return ctx.Err() == context.Canceled }

// safeRun converts panics inside a pipeline into errors so one bad job never takes the service down.
func (s *Service) safeRun(ctx context.Context, r *run, fn work) (jerr *contract.Error, err error) {
	defer func() {
		if p := recover(); p != nil {
			err = fmt.Errorf("panic: %v", p)
		}
	}()
	return fn(ctx, r)
}

// SubmitPipeline starts pipelines A-D for a queued job whose uploads are already saved.
func (s *Service) SubmitPipeline(job jobs.Job, opts Options, contentPath string) {
	s.start(job, func(ctx context.Context, r *run) (*contract.Error, error) { return r.pipeline(ctx) }, opts, contentPath)
}

// SubmitSingle starts one engine operation (the documented {engine, operation, input} job).
func (s *Service) SubmitSingle(job jobs.Job, spec orchestrator.Spec) {
	s.start(job, func(ctx context.Context, r *run) (*contract.Error, error) { return r.single(ctx, spec) }, Options{}, "")
}

// ---- run state -----------------------------------------------------------------------------------

type run struct {
	s           *Service
	job         jobs.Job
	opts        Options
	contentPath string
	ctx         context.Context
	log         *slog.Logger

	mu       sync.Mutex
	steps    []jobs.Step
	outRefs  []jobs.OutRef
	warnings []string
	percent  int

	mcqSummary map[string]any // set by the MCQ stage, copied into the job result
}

func (r *run) warn(format string, a ...any) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if len(r.warnings) < 50 {
		r.warnings = append(r.warnings, fmt.Sprintf(format, a...))
	}
}

func (r *run) addStep(st jobs.Step) int {
	r.mu.Lock()
	defer r.mu.Unlock()
	if st.Status == "" {
		st.Status = "pending"
	}
	r.steps = append(r.steps, st)
	r.persistLocked(st.Name)
	return len(r.steps) - 1
}

func (r *run) updateStep(i int, f func(*jobs.Step)) {
	r.mu.Lock()
	defer r.mu.Unlock()
	f(&r.steps[i])
	r.persistLocked(r.steps[i].Name)
}

// percent = finished work units / planned units (never goes backwards, 100 only when the job is finished)
func (r *run) persistLocked(stage string) {
	var total, done float64
	for _, st := range r.steps {
		t := 1.0
		d := 0.0
		if st.Total > 0 {
			t = float64(st.Total)
			d = float64(st.Done)
		} else if st.Status == "succeeded" || st.Status == "skipped" || st.Status == "failed" {
			d = 1
		}
		total += t
		done += d
	}
	p := 0
	if total > 0 {
		p = int(done / total * 99)
	}
	if p > r.percent {
		r.percent = p
	}
	prog := jobs.Progress{Percent: r.percent, Stage: stage, Steps: append([]jobs.Step(nil), r.steps...)}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := r.s.store.Update(ctx, r.job.JobID, jobs.Update{Progress: &prog}); err != nil {
		r.log.Warn("progress not saved", "error", err.Error())
	}
}

// call runs one engine operation as step i (attempt counts and timings recorded).
func (r *run) call(i int, spec orchestrator.Spec) (*contract.Response, *contract.Error, bool) {
	started := time.Now()
	r.updateStep(i, func(st *jobs.Step) { st.Status, st.StartedAt = "running", jobs.Now() })
	res := r.s.mgr.Exec(r.ctx, r.job.JobID, spec, orchestrator.Hooks{OnAttempt: func(n int) { r.updateStep(i, func(st *jobs.Step) { st.Attempts = n }) }})
	finish := func(status string, e *contract.Error, w []string) {
		r.updateStep(i, func(st *jobs.Step) {
			st.Status, st.FinishedAt, st.Error, st.Warnings = status, jobs.Now(), e, w
			st.DurationMS = float64(time.Since(started).Milliseconds())
			if st.Total > 0 && status == "succeeded" {
				st.Done = st.Total
			}
		})
	}
	switch {
	case res.Cancel:
		finish("failed", &contract.Error{Code: "cancelled", Message: "cancelled"}, nil)
		return nil, &contract.Error{Code: "cancelled", Message: "The job was cancelled"}, true
	case res.Err != nil:
		finish("failed", res.Err, nil)
		return res.Response, res.Err, false
	}
	var warns []string
	if res.Response.Metadata != nil {
		warns = res.Response.Metadata.Warnings
	}
	finish("succeeded", nil, warns)
	return res.Response, nil, false
}

// collect registers an engine output file as a downloadable job output (paths must stay inside this job's folder).
func (r *run) collect(prefix string, page int, refs []contract.Ref) map[string]string {
	paths := map[string]string{}
	r.mu.Lock()
	defer r.mu.Unlock()
	for _, ref := range refs {
		if ref.Kind != "file" || !strings.HasPrefix(ref.Path, workspace.JobRel(r.job.JobID)+"/") {
			continue
		}
		if abs, err := r.s.ws.Abs(ref.Path); err != nil || abs == "" {
			continue
		}
		id := prefix + ref.ID
		if len(id) > 64 {
			id = id[:64]
		}
		paths[ref.ID] = ref.Path
		if len(r.outRefs) < 5000 {
			size := int64(0)
			if ref.SizeBytes != nil {
				size = *ref.SizeBytes
			}
			r.outRefs = append(r.outRefs, jobs.OutRef{ID: id, Kind: kindOf(ref.MediaType), MediaType: ref.MediaType, SizeBytes: size, Page: page, Path: ref.Path})
		}
	}
	return paths
}

func kindOf(media string) string {
	switch {
	case strings.HasPrefix(media, "image/"):
		return "image"
	case media == "application/json":
		return "json"
	}
	return "file"
}

func decode(raw json.RawMessage, v any) error {
	if len(raw) == 0 {
		return fmt.Errorf("empty data")
	}
	return json.Unmarshal(raw, v)
}

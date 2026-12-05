package tests

import (
	"context"
	"errors"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
)

var fast = orchestrator.RetryPolicy{MaxAttempts: 3, BaseDelay: 5 * time.Millisecond, MaxDelay: 20 * time.Millisecond}

func newMgr(t *testing.T, mode string, env map[string]string, timeoutMS, conc int, p orchestrator.RetryPolicy) *orchestrator.Manager {
	return orchestrator.New(helperRegistry(t, mode, env, timeoutMS, conc), jobs.NewStore(), p)
}

func spec() orchestrator.Spec { return orchestrator.Spec{Engine: "helper-engine", Operation: "ping"} }

func TestManagerSuccess(t *testing.T) {
	job, resp, err := newMgr(t, "ok", nil, 5000, 1, fast).Run(context.Background(), spec())
	if err != nil || job.Status != jobs.Succeeded || job.Attempts != 1 || resp == nil {
		t.Fatalf("%v %+v", err, job)
	}
}

func TestManagerRetriesRetryableThenSucceeds(t *testing.T) {
	env := map[string]string{"HQM_TEST_COUNTER": filepath.Join(t.TempDir(), "n")}
	job, _, err := newMgr(t, "flaky", env, 5000, 1, fast).Run(context.Background(), spec())
	if err != nil || job.Status != jobs.Succeeded || job.Attempts != 3 {
		t.Fatalf("%v %+v", err, job)
	}
}

func TestManagerStopsAfterMaxAttempts(t *testing.T) {
	job, _, _ := newMgr(t, "always-retryable", nil, 5000, 1, fast).Run(context.Background(), spec())
	if job.Status != jobs.Failed || job.Attempts != 3 || job.Error == nil || job.Error.Code != "helper_failure" {
		t.Fatalf("%+v", job)
	}
}

func TestManagerDoesNotRetryNonRetryable(t *testing.T) {
	job, _, _ := newMgr(t, "fatal", nil, 5000, 1, fast).Run(context.Background(), spec())
	if job.Status != jobs.Failed || job.Attempts != 1 {
		t.Fatalf("%+v", job)
	}
	job, _, _ = newMgr(t, "garbage", nil, 5000, 1, fast).Run(context.Background(), spec())
	if job.Status != jobs.Failed || job.Attempts != 1 || job.Error.Code != "invalid_engine_response" {
		t.Fatalf("%+v", job)
	}
}

func TestManagerRetriesCrashes(t *testing.T) {
	job, _, _ := newMgr(t, "crash", nil, 5000, 1, fast).Run(context.Background(), spec())
	if job.Status != jobs.Failed || job.Attempts != 3 || job.Error.Code != "engine_crashed" {
		t.Fatalf("%+v", job)
	}
}

func TestManagerRejectsUnknownEngineAndOperation(t *testing.T) {
	m := newMgr(t, "ok", nil, 5000, 1, fast)
	if _, _, err := m.Run(context.Background(), orchestrator.Spec{Engine: "nope", Operation: "ping"}); !errors.Is(err, orchestrator.ErrUnknownEngine) {
		t.Fatalf("got %v", err)
	}
	if _, _, err := m.Run(context.Background(), orchestrator.Spec{Engine: "helper-engine", Operation: "extract_text"}); !errors.Is(err, orchestrator.ErrUnsupportedOperation) {
		t.Fatalf("got %v", err)
	}
}

func TestManagerCancellation(t *testing.T) {
	m := newMgr(t, "hang", nil, 20000, 1, fast)
	ctx, cancel := context.WithTimeout(context.Background(), 200*time.Millisecond)
	defer cancel()
	start := time.Now()
	job, _, _ := m.Run(ctx, spec())
	if job.Status != jobs.Cancelled && job.Status != jobs.Failed {
		t.Fatalf("%+v", job)
	}
	if time.Since(start) > 5*time.Second {
		t.Fatal("cancellation did not stop the engine promptly")
	}
}

func TestManagerHonoursPerEngineConcurrencyLimit(t *testing.T) {
	const jobsN, conc, perJob = 6, 2, 150 * time.Millisecond
	m := newMgr(t, "slow", nil, 5000, conc, fast)
	var wg sync.WaitGroup
	start := time.Now()
	for i := 0; i < jobsN; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if job, _, err := m.Run(context.Background(), spec()); err != nil || job.Status != jobs.Succeeded {
				t.Errorf("%v %+v", err, job)
			}
		}()
	}
	wg.Wait()
	// 6 jobs, 2 at a time, >=150ms each => at least 3 sequential waves (process start-up only adds time)
	if elapsed := time.Since(start); elapsed < 3*perJob-30*time.Millisecond {
		t.Fatalf("limit not enforced: finished in %v", elapsed)
	}
}

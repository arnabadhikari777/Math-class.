package tests

import (
	"context"
	"testing"

	"hybridquestionmaker/orchestrator/internal/jobs"
)

func TestJobStateMachine(t *testing.T) {
	s := jobs.NewStore()
	ctx := context.Background()
	j, _ := s.Create(ctx, jobs.NewJob("e", "ping", "owner"))
	if j.Status != jobs.Queued || j.Attempts != 0 {
		t.Fatalf("%+v", j)
	}
	steps := []jobs.Status{jobs.Running, jobs.Retrying, jobs.Running, jobs.Succeeded}
	for _, to := range steps {
		if _, err := s.Transition(ctx, j.JobID, to, nil); err != nil {
			t.Fatalf("-> %s: %v", to, err)
		}
	}
	got, _ := s.Get(ctx, j.JobID)
	if got.Attempts != 2 || !got.Status.Terminal() {
		t.Fatalf("%+v", got)
	}
	for _, to := range []jobs.Status{jobs.Running, jobs.Failed, jobs.Queued} {
		if _, err := s.Transition(ctx, j.JobID, to, nil); err == nil {
			t.Fatalf("terminal job accepted transition to %s", to)
		}
	}
	j2, _ := s.Create(ctx, jobs.NewJob("e", "ping", "owner"))
	if _, err := s.Transition(ctx, j2.JobID, jobs.Succeeded, nil); err == nil {
		t.Fatal("queued -> succeeded must be illegal")
	}
	if _, err := s.Transition(ctx, "missing", jobs.Running, nil); err == nil {
		t.Fatal("unknown job must error")
	}
}

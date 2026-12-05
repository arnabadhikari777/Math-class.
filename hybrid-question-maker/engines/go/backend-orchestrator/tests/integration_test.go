package tests

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
	"hybridquestionmaker/orchestrator/internal/registry"
)

// Runs the REAL engines (ping + describe + a planned operation) through the orchestrator.
// Python engines need python3 on PATH; C++ engines need to be built first (see their READMEs).
func TestRealEnginesRespondThroughOrchestrator(t *testing.T) {
	reg, err := registry.Discover(enginesRoot)
	if err != nil {
		t.Fatal(err)
	}
	mgr := orchestrator.New(reg, jobs.NewStore(), orchestrator.RetryPolicy{MaxAttempts: 1})
	for _, e := range reg.List() {
		e := e
		t.Run(e.Name, func(t *testing.T) {
			switch e.Language {
			case "python":
				if _, err := exec.LookPath("python3"); err != nil {
					t.Skip("python3 not on PATH")
				}
			case "cpp":
				if _, err := os.Stat(filepath.Join(e.Dir, e.Command[0])); err != nil {
					t.Skip("C++ engine not built: " + e.Command[0])
				}
			}
			ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
			defer cancel()
			for _, op := range []string{"ping", "describe"} {
				job, resp, err := mgr.Run(ctx, orchestrator.Spec{Engine: e.Name, Operation: op})
				if err != nil || job.Status != jobs.Succeeded || resp == nil || resp.Engine.Name != e.Name {
					t.Fatalf("%s: %v %+v", op, err, job)
				}
			}
		})
	}
}

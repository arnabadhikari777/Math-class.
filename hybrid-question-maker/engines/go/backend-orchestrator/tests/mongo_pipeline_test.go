package tests

import (
	"context"
	"io"
	"log/slog"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
	"hybridquestionmaker/orchestrator/internal/registry"
	"hybridquestionmaker/orchestrator/internal/service"
	"hybridquestionmaker/orchestrator/internal/workspace"
)

// End to end with real engines AND the real Mongo store: job persisted through the pipeline, survives a "restart".
func TestEndToEndWithMongoPersistence(t *testing.T) {
	m, uri, db := connect(t)
	base := realEnv(t, nil) // skips when engines are unavailable; we only reuse its registry/work dir layout
	reg, _ := registry.Discover(enginesRoot)
	ws, _ := workspace.Open(t.TempDir())
	cfg := base.cfg
	log := slog.New(slog.NewTextHandler(io.Discard, nil))
	mgr := orchestrator.New(reg, m, orchestrator.RetryPolicy{MaxAttempts: 2, BaseDelay: 5 * time.Millisecond, MaxDelay: 20 * time.Millisecond})
	mgr.SetWorkDir(ws.Root)
	svc := service.New(mgr, m, ws, service.Config{MaxJobs: 2, PageWorkers: 2, JobTimeout: 3 * time.Minute}, log)
	srv := httptest.NewServer(api.New(cfg, m, svc, log, "ok"))
	defer srv.Close()
	e := &env{t: t, srv: srv, store: m, svc: svc, ws: ws, cfg: cfg}

	id := jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "normal_pdf", "ai": map[string]any{"operation": "reason_math"}, "pages": []int{1}}, upload{name: "p.pdf", fixture: "text_en.pdf"}))
	job := e.wait(id, keyAlice)
	if job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	c := e.result(id, keyAlice)
	if !strings.Contains(pageText(pages(c)[0]), "2x + 3 = 11") || c["ai"].(map[string]any)["validated"] != true {
		t.Fatalf("%+v", c)
	}
	if rd := e.get("/api/v1/health/ready", ""); rd.Status != 200 || rd.data()["checks"].(map[string]any)["database_init"].(map[string]any)["status"] != "ok" {
		t.Fatalf("%d %s", rd.Status, rd.Raw)
	}
	svc.Shutdown(context.Background())

	// a second instance on the same database sees the persisted job, including progress and outputs
	m2, err := jobs.ConnectMongo(context.Background(), uri, db, 5*time.Second, false)
	if err != nil {
		t.Fatal(err)
	}
	defer m2.Close(context.Background())
	again, err := m2.Get(context.Background(), id)
	if err != nil || again.Status != jobs.Succeeded || again.Progress.Percent != 100 || len(again.OutputRefs) == 0 || again.Owner != "alice" {
		t.Fatalf("%v %+v", err, again)
	}
}

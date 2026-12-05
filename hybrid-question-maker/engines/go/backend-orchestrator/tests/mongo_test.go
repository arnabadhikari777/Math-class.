package tests

import (
	"context"
	"fmt"
	"os"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"go.mongodb.org/mongo-driver/v2/bson"
	"go.mongodb.org/mongo-driver/v2/mongo"
	"go.mongodb.org/mongo-driver/v2/mongo/options"

	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/jobs"
)

// These tests run against a REAL MongoDB-protocol server through the official Go driver.
// Set HYBRID_TEST_MONGODB_URI (e.g. mongodb://127.0.0.1:27017). They are skipped otherwise.
func mongoURI(t *testing.T) string {
	u := os.Getenv("HYBRID_TEST_MONGODB_URI")
	if u == "" {
		t.Skip("HYBRID_TEST_MONGODB_URI not set: MongoDB integration tests skipped")
	}
	return u
}

var dbSeq atomic.Int64

func testDB(t *testing.T, uri string) string {
	name := fmt.Sprintf("hybrid_test_%d_%d", time.Now().UnixNano()%1_000_000_000, dbSeq.Add(1))
	t.Cleanup(func() {
		c, err := mongo.Connect(options.Client().ApplyURI(uri))
		if err == nil {
			_ = c.Database(name).Drop(context.Background())
			_ = c.Disconnect(context.Background())
		}
	})
	return name
}

func connect(t *testing.T) (*jobs.Mongo, string, string) {
	uri := mongoURI(t)
	db := testDB(t, uri)
	m, err := jobs.ConnectMongo(context.Background(), uri, db, 5*time.Second, false)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = m.Close(context.Background()) })
	return m, uri, db
}

func TestMongoRejectsNonHybridDatabaseNames(t *testing.T) {
	uri := mongoURI(t)
	for _, name := range []string{"math_class", "admin", "test", "", "hybrid;drop", "hybrid/x"} {
		if _, err := jobs.ConnectMongo(context.Background(), uri, name, time.Second, false); err == nil {
			t.Errorf("database %q must be refused", name)
		}
	}
}

func TestMongoRefusesDatabaseWithForeignCollections(t *testing.T) {
	uri := mongoURI(t)
	db := testDB(t, uri)
	c, _ := mongo.Connect(options.Client().ApplyURI(uri))
	defer c.Disconnect(context.Background())
	if _, err := c.Database(db).Collection("users").InsertOne(context.Background(), bson.D{{Key: "x", Value: 1}}); err != nil {
		t.Fatal(err)
	}
	if _, err := jobs.ConnectMongo(context.Background(), uri, db, 5*time.Second, false); err == nil {
		t.Fatal("a database holding another application's collections must be refused")
	}
	if m, err := jobs.ConnectMongo(context.Background(), uri, db, 5*time.Second, true); err != nil {
		t.Fatalf("explicit override should work: %v", err)
	} else {
		_ = m.Close(context.Background())
	}
}

func TestMongoStoreRoundTripAndIdempotentInit(t *testing.T) {
	m, uri, db := connect(t)
	ctx := context.Background()
	j := jobs.NewJob("orchestrator", "pipeline", "alice")
	j.Pipeline, j.Options = "auto", map[string]any{"dpi": 250, "languages": "ben+eng"}
	j.Files = []jobs.FileInfo{{Name: "a.pdf", Kind: "pdf", SizeBytes: 12, Path: "jobs/x/upload/001.pdf"}}
	j.Progress = &jobs.Progress{Percent: 0, Stage: "queued"}
	got, err := m.Create(ctx, j)
	if err != nil || got.JobID != j.JobID {
		t.Fatal(err)
	}
	read, err := m.Get(ctx, j.JobID)
	if err != nil || read.Owner != "alice" || read.Files[0].Path != "jobs/x/upload/001.pdf" || read.Options["languages"] != "ben+eng" || read.Progress.Stage != "queued" {
		t.Fatalf("%v %+v", err, read)
	}
	if _, err := m.Get(ctx, "job-nonexistent0"); err != jobs.ErrNotFound {
		t.Fatalf("%v", err)
	}
	refs := []jobs.OutRef{{ID: "f1-page", Kind: "image", MediaType: "image/png", SizeBytes: 9, Page: 2, Path: "jobs/x/out/p.png"}}
	path, warns := "jobs/x/structured_content.json", []string{"w1"}
	if err := m.Update(ctx, j.JobID, jobs.Update{Progress: &jobs.Progress{Percent: 40, Stage: "ocr", Steps: []jobs.Step{{Name: "s", Status: "running", Done: 1, Total: 4}}},
		OutputRefs: &refs, Result: map[string]any{"pages": 3}, ResultPath: &path, Warnings: &warns}); err != nil {
		t.Fatal(err)
	}
	read, _ = m.Get(ctx, j.JobID)
	if read.Progress.Percent != 40 || read.Progress.Steps[0].Total != 4 || read.OutputRefs[0].Path != "jobs/x/out/p.png" || read.ResultPath != path || read.Warnings[0] != "w1" {
		t.Fatalf("%+v", read)
	}
	if err := m.Update(ctx, "job-nonexistent0", jobs.Update{}); err != jobs.ErrNotFound {
		t.Fatalf("%v", err)
	}
	// second start-up on the same database is idempotent (collection, indexes, meta document)
	m2, err := jobs.ConnectMongo(ctx, uri, db, 5*time.Second, false)
	if err != nil {
		t.Fatal(err)
	}
	defer m2.Close(ctx)
	if r2, err := m2.Get(ctx, j.JobID); err != nil || r2.JobID != j.JobID {
		t.Fatalf("a restarted instance must see persisted jobs: %v", err)
	}
	if err := m.Ping(ctx); err != nil {
		t.Fatal(err)
	}
}

// isFerretDB reports whether the test server is FerretDB (MongoDB wire-compatible, but not MongoDB).
func isFerretDB(t *testing.T, uri string) bool {
	c, err := mongo.Connect(options.Client().ApplyURI(uri))
	if err != nil {
		return false
	}
	defer c.Disconnect(context.Background())
	var out bson.M
	if err := c.Database("admin").RunCommand(context.Background(), bson.D{{Key: "buildInfo", Value: 1}}).Decode(&out); err != nil {
		return false
	}
	_, has := out["ferretdbVersion"]
	return has
}

func TestMongoTransitionsAreAtomicAndLegal(t *testing.T) {
	m, uri, _ := connect(t)
	concurrent := !isFerretDB(t, uri) // single-document updates are atomic in MongoDB; FerretDB (SQLite handler) does not promise it
	ctx := context.Background()
	j, _ := m.Create(ctx, jobs.NewJob("e", "o", "alice"))
	if _, err := m.Transition(ctx, j.JobID, jobs.Succeeded, nil); err == nil {
		t.Fatal("queued -> succeeded must be illegal")
	}
	var wins atomic.Int32
	var wg sync.WaitGroup
	if !concurrent {
		t.Log("FerretDB detected: skipping the concurrent-winner assertion (needs real MongoDB); running one sequential transition instead")
		if _, err := m.Transition(ctx, j.JobID, jobs.Running, nil); err != nil {
			t.Fatal(err)
		}
		wins.Store(1)
	}
	for i := 0; i < 12 && concurrent; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if _, err := m.Transition(ctx, j.JobID, jobs.Running, nil); err == nil {
				wins.Add(1)
			}
		}()
	}
	wg.Wait()
	if wins.Load() != 1 {
		t.Fatalf("exactly one concurrent queued->running must win, got %d", wins.Load())
	}
	cur, _ := m.Get(ctx, j.JobID)
	if cur.Status != jobs.Running || cur.Attempts != 1 {
		t.Fatalf("%+v", cur)
	}
	for _, to := range []jobs.Status{jobs.Retrying, jobs.Running} {
		if _, err := m.Transition(ctx, j.JobID, to, &contract.Error{Code: "x", Message: "m", Retryable: true}); err != nil {
			t.Fatalf("-> %s: %v", to, err)
		}
	}
	done, err := m.Transition(ctx, j.JobID, jobs.Failed, &contract.Error{Code: "boom", Message: "failed", Retryable: false, Details: map[string]any{"step": "ocr"}})
	if err != nil || done.Attempts != 2 || done.Error.Code != "boom" || done.Error.Details["step"] != "ocr" {
		t.Fatalf("%v %+v", err, done)
	}
	for _, to := range []jobs.Status{jobs.Running, jobs.Succeeded, jobs.Queued, jobs.Cancelled} {
		if _, err := m.Transition(ctx, j.JobID, to, nil); err == nil {
			t.Fatalf("terminal job accepted %s", to)
		}
	}
	if _, err := m.Transition(ctx, "job-nonexistent0", jobs.Running, nil); err != jobs.ErrNotFound {
		t.Fatalf("%v", err)
	}
	if ok, _ := m.Get(ctx, j.JobID); ok.Status != jobs.Failed {
		t.Fatal("failed transitions must not change the record")
	}
}

func TestMongoListCancelRestartAndExpiry(t *testing.T) {
	m, _, _ := connect(t)
	ctx := context.Background()
	var a, b jobs.Job
	for i, owner := range []string{"alice", "bob", "alice"} {
		j := jobs.NewJob("e", "o", owner)
		j.CreatedAt = fmt.Sprintf("2026-01-0%dT00:00:00Z", i+1)
		created, _ := m.Create(ctx, j)
		if i == 0 {
			a = created
		}
		if i == 1 {
			b = created
		}
	}
	if l, _ := m.List(ctx, "alice", false, 10); len(l) != 2 || l[0].CreatedAt < l[1].CreatedAt {
		t.Fatalf("alice's jobs, newest first: %+v", l)
	}
	if l, _ := m.List(ctx, "alice", true, 10); len(l) != 3 {
		t.Fatalf("admin sees all: %d", len(l))
	}
	if l, _ := m.List(ctx, "alice", false, 1); len(l) != 1 {
		t.Fatalf("limit: %d", len(l))
	}
	c, err := m.RequestCancel(ctx, a.JobID)
	if err != nil || !c.CancelRequested {
		t.Fatalf("%v %+v", err, c)
	}
	_, _ = m.Transition(ctx, b.JobID, jobs.Running, nil)
	_, _ = m.Transition(ctx, b.JobID, jobs.Succeeded, nil)
	if c, _ := m.RequestCancel(ctx, b.JobID); c.CancelRequested || c.Status != jobs.Succeeded {
		t.Fatalf("finished jobs are left untouched: %+v", c)
	}
	if _, err := m.RequestCancel(ctx, "job-nonexistent0"); err != jobs.ErrNotFound {
		t.Fatalf("%v", err)
	}
	if n, _ := m.FailInterrupted(ctx, "2000-01-01T00:00:00Z"); n != 0 {
		t.Fatalf("fresh jobs must survive another instance's start-up: %d", n)
	}
	n, err := m.FailInterrupted(ctx, time.Now().Add(time.Hour).UTC().Format(time.RFC3339))
	if err != nil || n != 2 {
		t.Fatalf("restart recovery must fail the 2 unfinished jobs: %d %v", n, err)
	}
	if got, _ := m.Get(ctx, a.JobID); got.Status != jobs.Failed || got.Error.Code != "interrupted" {
		t.Fatalf("%+v", got)
	}
	ex, err := m.Expired(ctx, "2999-01-01T00:00:00Z", 10)
	if err != nil || len(ex) != 3 {
		t.Fatalf("%d %v", len(ex), err)
	}
	if ex, _ := m.Expired(ctx, "2000-01-01T00:00:00Z", 10); len(ex) != 0 {
		t.Fatalf("%d", len(ex))
	}
}

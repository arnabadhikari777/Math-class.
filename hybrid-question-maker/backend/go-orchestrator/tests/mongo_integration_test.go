package tests

import (
	"context"
	"fmt"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"go.mongodb.org/mongo-driver/v2/bson"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/database"
	"hybridquestionmaker/orchestrator/internal/questionbank"
	"hybridquestionmaker/orchestrator/internal/scheduler"
)

// These tests need a real MongoDB: set HQM_TEST_MONGODB_URI (for example mongodb://127.0.0.1:27017).
// With HQM_REQUIRE_INTEGRATION=1 a missing server is a FAILURE, not a skip. Every test uses its own throw-away database
// named hybrid_test_<random>; nothing else on the server is touched.

func testMongoURI(t *testing.T) string {
	t.Helper()
	uri := os.Getenv("HQM_TEST_MONGODB_URI")
	if uri == "" {
		if os.Getenv("HQM_REQUIRE_INTEGRATION") == "1" {
			t.Fatal("HQM_TEST_MONGODB_URI is not set but integration tests are required")
		}
		t.Skip("HQM_TEST_MONGODB_URI not set")
	}
	return uri
}

func openTestDB(t *testing.T) (*database.DB, string) {
	t.Helper()
	uri := testMongoURI(t)
	name := fmt.Sprintf("hybrid_test_%d", time.Now().UnixNano())
	db, err := database.Connect(testCtx(t), uri, name, 5*time.Second)
	if err != nil {
		if os.Getenv("HQM_REQUIRE_INTEGRATION") == "1" {
			t.Fatalf("MongoDB not reachable: %v", err)
		}
		t.Skipf("MongoDB not reachable: %v", err)
	}
	t.Cleanup(func() { // the ONLY place that drops anything: the unique throw-away test database created above
		if strings.HasPrefix(name, "hybrid_test_") || strings.HasPrefix(name, "shared_app_db_") {
			_ = db.Database().Drop(context.Background())
		}
		_ = db.Close(context.Background())
	})
	return db, uri
}

func docCount(t *testing.T, db *database.DB, coll string) int64 {
	t.Helper()
	n, err := db.Database().Collection(coll).CountDocuments(testCtx(t), bson.D{})
	if err != nil {
		t.Fatal(err)
	}
	return n
}

// seedExistingProject recreates what the previous deployment left in the database: questions, a job record, the schema marker.
func seedExistingProject(t *testing.T, db *database.DB) {
	t.Helper()
	ctx := testCtx(t)
	store, err := questionbank.NewMongo(ctx, db.Database()) // creates the original indexes exactly as before
	if err != nil {
		t.Fatal(err)
	}
	set := questionbank.Set{Owner: "teacher-1", Name: "Old extraction", ID: "set-old-1", Status: "complete", CreatedAt: time.Now().UTC(), UpdatedAt: time.Now().UTC()}
	if err := store.CreateSet(ctx, set); err != nil {
		t.Fatal(err)
	}
	var qs []questionbank.Question
	for i := 0; i < 3; i++ {
		qs = append(qs, questionbank.FromValidated(questionbank.ValidateQuestions([]map[string]any{{"question_text": fmt.Sprintf("Old question number %d?", i), "options": []any{"1", "2", "3", "4"}, "correct_option": "A"}})[0],
			"teacher-1", "job-old", set.ID, "extracted", time.Now()))
	}
	if n, _, err := store.InsertQuestions(ctx, qs); err != nil || n != 3 {
		t.Fatalf("seed questions: %d %v", n, err)
	}
	if _, err := db.Database().Collection(database.CollJobs).InsertMany(ctx, []any{bson.D{{Key: "_id", Value: "job-old"}, {Key: "status", Value: "succeeded"}}, bson.D{{Key: "_id", Value: "job-old-2"}, {Key: "status", Value: "failed"}}}); err != nil {
		t.Fatal(err)
	}
	if _, err := db.Database().Collection(database.CollMeta).InsertOne(ctx, bson.D{{Key: "_id", Value: "schema"}, {Key: "schema_version", Value: 1}}); err != nil {
		t.Fatal(err)
	}
}

func TestMongoDetectsDatabaseNameAndExistingCollections(t *testing.T) {
	db, _ := openTestDB(t)
	seedExistingProject(t, db)
	inv, err := db.Inventory(testCtx(t))
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(inv.Database, "hybrid_test_") || inv.Database != db.Name() {
		t.Fatalf("database name: %q", inv.Database)
	}
	got := map[string]database.CollectionInfo{}
	for _, c := range inv.Collections {
		got[c.Name] = c
	}
	for coll, docs := range map[string]int64{database.CollQuestions: 3, database.CollSets: 1, database.CollJobs: 2, database.CollMeta: 1} {
		c, ok := got[coll]
		if !ok || !c.Owned || c.Documents != docs {
			t.Errorf("%s: %+v (want %d documents)", coll, c, docs)
		}
	}
	if len(got[database.CollQuestions].Indexes) < 2 {
		t.Errorf("existing indexes must be listed: %v", got[database.CollQuestions].Indexes)
	}
	if !inv.MetaPresent || inv.SchemaVersion == nil || *inv.SchemaVersion != 1 || inv.ForeignCount != 0 {
		t.Errorf("%+v", inv)
	}
}

func TestSafeInitIsNonDestructiveAndIdempotent(t *testing.T) {
	db, _ := openTestDB(t)
	seedExistingProject(t, db)
	ctx := testCtx(t)
	before, _ := db.Inventory(ctx)
	qBefore, jBefore := docCount(t, db, database.CollQuestions), docCount(t, db, database.CollJobs)

	for i := 0; i < 3; i++ { // running initialisation again and again changes nothing that exists
		rep, err := db.SafeInit(ctx, false)
		if err != nil {
			t.Fatal(err)
		}
		// hqm_sso_nonces (Phase 1.1) and the five Phase 2 collections were missing; the legacy ones are never recreated
		if i == 0 && len(rep.CreatedCollections) != 6 {
			t.Errorf("first run created %v", rep.CreatedCollections)
		}
		if i > 0 && len(rep.CreatedCollections) != 0 {
			t.Errorf("run %d created %v", i, rep.CreatedCollections)
		}
		if _, err := questionbank.NewMongo(ctx, db.Database()); err != nil {
			t.Fatalf("existing indexes must be accepted unchanged: %v", err)
		}
		if _, err := database.NewMongoNonces(ctx, db); err != nil {
			t.Fatal(err)
		}
	}
	after, _ := db.Inventory(ctx)
	have := map[string]database.CollectionInfo{}
	for _, c := range after.Collections {
		have[c.Name] = c
	}
	for _, c := range before.Collections {
		a, ok := have[c.Name]
		if !ok {
			t.Fatalf("collection %s disappeared", c.Name)
		}
		for _, idx := range c.Indexes {
			found := false
			for _, ai := range a.Indexes {
				found = found || ai == idx
			}
			if !found {
				t.Errorf("index %s.%s disappeared", c.Name, idx)
			}
		}
	}
	if docCount(t, db, database.CollQuestions) != qBefore || docCount(t, db, database.CollJobs) != jBefore {
		t.Fatal("existing questions or job records changed")
	}
	// the schema marker that was there stays the same document
	var meta bson.M
	if err := db.Database().Collection(database.CollMeta).FindOne(ctx, bson.D{{Key: "_id", Value: "schema"}}).Decode(&meta); err != nil || meta["schema_version"] != int32(1) {
		t.Fatalf("%v %v", err, meta)
	}
}

func TestSafeInitDoesNotCreateOrTouchTheJobsCollection(t *testing.T) {
	db, _ := openTestDB(t)
	if _, err := db.SafeInit(testCtx(t), false); err != nil {
		t.Fatal(err)
	}
	inv, _ := db.Inventory(testCtx(t))
	for _, c := range inv.Collections {
		if c.Name == database.CollJobs {
			t.Fatal("Phase 1 must not create hqm_jobs (the cancelled pipeline's collection)")
		}
	}
	if len(inv.Collections) != len(database.OwnedCollections) {
		t.Fatalf("%+v", inv.Collections)
	}
}

// Phase 1.1: shared databases are accepted. Foreign collections must not block SafeInit
// and must remain completely unchanged (Test B, C, E).
func TestSafeInitAcceptsSharedDatabaseWithForeignCollections(t *testing.T) {
	db, _ := openTestDB(t)
	ctx := testCtx(t)
	if _, err := db.Database().Collection("users").InsertOne(ctx, bson.D{{Key: "name", Value: "someone"}}); err != nil {
		t.Fatal(err)
	}
	if _, err := db.Database().Collection("app_settings").InsertOne(ctx, bson.D{{Key: "k", Value: "v"}}); err != nil {
		t.Fatal(err)
	}
	// No override needed: shared DBs are always accepted.
	rep, err := db.SafeInit(ctx, false)
	if err != nil {
		t.Fatalf("shared database must initialise successfully: %v", err)
	}
	if len(rep.CreatedCollections) == 0 {
		t.Error("expected HQM collections to be created")
	}
	// Foreign data must remain untouched.
	if docCount(t, db, "users") != 1 {
		t.Fatal("foreign data must never be touched")
	}
	if docCount(t, db, "app_settings") != 1 {
		t.Fatal("foreign data must never be touched")
	}
	// Inventory reports foreign collections as metadata-only (no document counts).
	inv, err := db.Inventory(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if inv.ForeignCount < 2 {
		t.Errorf("expected foreign collections to be counted, got %d", inv.ForeignCount)
	}
	for _, c := range inv.Collections {
		if !c.Owned {
			if c.Documents != 0 {
				t.Errorf("foreign collection %s must not expose document count (got %d)", c.Name, c.Documents)
			}
			if len(c.Indexes) != 0 {
				t.Errorf("foreign collection %s must not expose indexes", c.Name)
			}
		}
	}
	// Idempotent with foreign collections still present.
	rep2, err := db.SafeInit(ctx, false)
	if err != nil {
		t.Fatal(err)
	}
	if len(rep2.CreatedCollections) != 0 {
		t.Errorf("second SafeInit should create nothing: %v", rep2.CreatedCollections)
	}
	if docCount(t, db, "users") != 1 {
		t.Fatal("foreign data must never be touched on re-init")
	}
}

// Test G: database name does not need to start with "hybrid".
func TestConnectAcceptsNonHybridDatabaseName(t *testing.T) {
	uri := testMongoURI(t)
	name := fmt.Sprintf("shared_app_db_%d", time.Now().UnixNano())
	db, err := database.Connect(testCtx(t), uri, name, 5*time.Second)
	if err != nil {
		if os.Getenv("HQM_REQUIRE_INTEGRATION") == "1" {
			t.Fatalf("Connect with non-hybrid name failed: %v", err)
		}
		t.Skipf("MongoDB not reachable: %v", err)
	}
	t.Cleanup(func() {
		_ = db.Database().Drop(context.Background())
		_ = db.Close(context.Background())
	})
	if db.Name() != name {
		t.Fatalf("got %q want %q", db.Name(), name)
	}
	if _, err := db.SafeInit(testCtx(t), false); err != nil {
		t.Fatal(err)
	}
}

// Test H: invalid MongoDB database names are rejected safely.
func TestConnectRejectsInvalidDatabaseNames(t *testing.T) {
	uri := "mongodb://127.0.0.1:27017" // not contacted when name is invalid
	for _, bad := range []string{"", "has space", "has/slash", `has\backslash`, `has"quote`, "has$dollar", "system.admin"} {
		_, err := database.Connect(testCtx(t), uri, bad, 100*time.Millisecond)
		if err == nil {
			t.Errorf("name %q should be rejected", bad)
		}
	}
}

func TestValidateDatabaseName(t *testing.T) {
	if err := database.ValidateDatabaseName("production"); err != nil {
		t.Errorf("production should be valid: %v", err)
	}
	if err := database.ValidateDatabaseName("hybrid_question_maker"); err != nil {
		t.Errorf("hybrid_question_maker should still be valid: %v", err)
	}
	if err := database.ValidateDatabaseName("foo/bar"); err == nil {
		t.Error("slash should be rejected")
	}
}

func TestMongoErrorsNeverContainTheConnectionString(t *testing.T) {
	uri := "mongodb://hqmuser:TopSecretPw9@127.0.0.1:1/?serverSelectionTimeoutMS=300"
	_, err := database.Connect(testCtx(t), uri, "hybrid_test_unreachable", 400*time.Millisecond)
	if err == nil {
		t.Fatal("an unreachable server must be reported")
	}
	if strings.Contains(err.Error(), "TopSecretPw9") {
		t.Fatalf("connection error leaks the password: %v", err)
	}
	if err := database.ValidateURI("mongodb://u:p@host:notaport/"); err == nil || strings.Contains(err.Error(), ":p@") {
		t.Fatalf("%v", err)
	}
}

// serverOn builds the real HTTP layer on top of a Mongo-backed store and nonce store (a "process start").
func serverOn(t *testing.T, db *database.DB) *httptest.Server {
	t.Helper()
	reg := testRegistry(t)
	store, err := questionbank.NewMongo(testCtx(t), db.Database())
	if err != nil {
		t.Fatal(err)
	}
	nonces, err := database.NewMongoNonces(testCtx(t), db)
	if err != nil {
		t.Fatal(err)
	}
	mgr := newManager(t, reg, newFake(t, reg, "fake-a", "normal", nil), newFake(t, reg, "fake-b", "normal", nil))
	mgr.StartAll(testCtx(t))
	cfg := testConfig()
	srv := httptest.NewServer(api.New(api.Deps{Cfg: cfg, Log: discard(), DB: db, DBInit: "ok", Questions: store, Nonces: nonces, Manager: mgr,
		Scheduler: scheduler.New(mgr, 2, discard()), Contracts: reg}))
	t.Cleanup(srv.Close)
	return srv
}

func TestWithRealMongoSSOIsSingleUseAcrossRestartsAndDataPersists(t *testing.T) {
	db, _ := openTestDB(t)
	if _, err := db.SafeInit(testCtx(t), false); err != nil {
		t.Fatal(err)
	}
	s1 := serverOn(t, db)
	e1 := &env{t: t, srv: s1}
	tok := launchToken("teacher-m", nil)
	r := e1.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tok})
	if r.Status != 200 {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	sess := r.data()["session_token"].(string)
	c := e1.postJSON("/api/v1/questions", sess, newQuestion("Persisted question number one?"))
	if c.Status != 201 {
		t.Fatalf("%d %s", c.Status, c.Raw)
	}
	qid := c.data()["id"].(string)

	// "restart": a second server (new process state) on the same database
	s2 := serverOn(t, db)
	e2 := &env{t: t, srv: s2}
	if again := e2.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tok}); again.Status != 401 {
		t.Fatalf("a launch token used before the restart must stay used: %d", again.Status)
	}
	if got := e2.get("/api/v1/questions/"+qid, sess); got.Status != 200 || got.data()["question_text"] != "Persisted question number one?" {
		t.Fatalf("the session and the stored question must survive a restart: %d %s", got.Status, got.Raw)
	}
	// duplicate protection comes from the unique index kept from the previous deployment
	dup := e2.postJSON("/api/v1/questions", sess, newQuestion("Persisted question number one?"))
	if dup.Status == 201 && docCount(t, db, database.CollQuestions) > 1 {
		t.Fatalf("the same question was stored twice: %d %s", dup.Status, dup.Raw)
	}
	// the nonce is persisted with an expiry (TTL index) in the existing collection
	if docCount(t, db, database.CollNonces) != 1 {
		t.Fatal("expected exactly one stored nonce")
	}
	status := e2.get("/api/v1/system/status", sess)
	inv := status.data()["database"].(map[string]any)["inventory"].(map[string]any)
	if status.Status != 200 || inv["database"] != db.Name() || len(inv["collections"].([]any)) < 4 {
		t.Fatalf("status must report the detected database: %s", status.Raw)
	}
	// and Math Class's own token minting cannot be confused with a session
	if x := e2.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": sess}); x.Status != 401 {
		t.Fatal("a session token is not a launch token")
	}
	_ = auth.TypLaunch
}

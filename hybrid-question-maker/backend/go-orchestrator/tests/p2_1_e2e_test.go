package tests

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/qsets"
	"hybridquestionmaker/orchestrator/internal/questionbank"
	"hybridquestionmaker/orchestrator/internal/scheduler"
)

// fakeProviders is ONE real HTTP server that speaks the Gemini and the OpenAI wire formats. It is the only fake in these tests:
// the Go orchestrator, the Python engine (real adapters, key pools, fallback, validation) and the Rust and C++ verification
// engines are the real programs. No real provider is ever contacted.
type fakeProviders struct {
	srv        *httptest.Server
	mu         sync.Mutex
	geminiKey  []string
	openaiKey  []string
	violations []string // anything in a request that does not follow the provider's documented wire format
	served     int      // questions the OpenAI side has answered
	limit      int      // after this many answers OpenAI reports the model as unknown (an outage that nothing can fix by retrying)
	qs         []map[string]any
}

func newFakeProviders(t *testing.T) *fakeProviders {
	f := &fakeProviders{limit: 1 << 30}
	mk := func(text string, opts [4]string, correct string, check any) map[string]any {
		return map[string]any{"question_text": text, "options": map[string]any{"A": opts[0], "B": opts[1], "C": opts[2], "D": opts[3]}, "correct_option": correct,
			"explanation": "Worked out step by step.", "check": check}
	}
	val := func(expr string) any { return map[string]any{"kind": "value", "expression": expr} }
	f.qs = []map[string]any{
		mk("What is 12 x 7?", [4]string{"74", "84", "94", "82"}, "B", val("12*7")),
		mk("A pencil costs 8 rupees. What is the cost of 9 pencils?", [4]string{"62", "72", "82", "92"}, "B", val("9*8")),
		mk("Solve for x: 3x + 4 = 19", [4]string{"3", "4", "5", "6"}, "C", map[string]any{"kind": "equation", "equation": "3*x+4=19", "variable": "x"}),
		mk("What is 15 + 27?", [4]string{"41", "42", "43", "52"}, "B", val("15+27")),
		mk("What is 100 - 37?", [4]string{"53", "63", "73", "67"}, "B", val("100-37")),
		mk("What is 6 x 9?", [4]string{"45", "54", "56", "64"}, "B", val("6*9")),
	}
	f.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		f.mu.Lock()
		defer f.mu.Unlock()
		bad := func(format string, a ...any) {
			f.violations = append(f.violations, fmt.Sprintf(r.URL.Path+": "+format, a...))
		}
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		if r.Method != http.MethodPost || r.Header.Get("Content-Type") != "application/json" {
			bad("method/content-type %s %q", r.Method, r.Header.Get("Content-Type"))
		}
		switch {
		case strings.HasPrefix(r.URL.Path, "/gemini/"): // Gemini is out of quota the whole time
			if r.URL.Path != "/gemini/models/gemini-e2e:generateContent" || r.Header.Get("x-goog-api-key") == "" || r.URL.RawQuery != "" {
				bad("gemini request must be POST models/<model>:generateContent with the key in x-goog-api-key and not in the URL")
			}
			f.geminiKey = append(f.geminiKey, r.Header.Get("x-goog-api-key"))
			w.WriteHeader(429)
			_, _ = w.Write([]byte(`{"error":{"code":429,"message":"Resource has been exhausted (e.g. check quota).","status":"RESOURCE_EXHAUSTED"}}`))
		case strings.HasPrefix(r.URL.Path, "/openai/"):
			auth := r.Header.Get("Authorization")
			if r.URL.Path != "/openai/chat/completions" || !strings.HasPrefix(auth, "Bearer ") || r.URL.RawQuery != "" {
				bad("openai request must be POST chat/completions with Authorization: Bearer <key>")
			}
			if body["model"] != "gpt-e2e" || body["messages"] == nil || body["response_format"] == nil || body["max_completion_tokens"] == nil || body["max_tokens"] != nil {
				bad("openai body must carry model, messages, response_format and max_completion_tokens (not max_tokens): %v", body)
			}
			f.openaiKey = append(f.openaiKey, strings.TrimPrefix(auth, "Bearer "))
			if f.served >= f.limit {
				w.WriteHeader(404)
				_, _ = w.Write([]byte(`{"error":{"message":"The model ` + "`gpt-e2e`" + ` does not exist","type":"invalid_request_error","code":"model_not_found"}}`))
				return
			}
			text, _ := json.Marshal(f.qs[f.served%len(f.qs)])
			f.served++
			// strict structured output makes the model fill unused optional fields with null: the engine normalises them away
			_ = json.NewEncoder(w).Encode(map[string]any{"choices": []any{map[string]any{"index": 0, "finish_reason": "stop", "message": map[string]any{"role": "assistant", "content": string(text)}}}})
		default:
			w.WriteHeader(404)
		}
	}))
	t.Cleanup(f.srv.Close)
	return f
}

func (f *fakeProviders) set(limit int) {
	f.mu.Lock()
	f.limit = limit
	f.mu.Unlock()
}

func (f *fakeProviders) calls() (gemini, openai []string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]string(nil), f.geminiKey...), append([]string(nil), f.openaiKey...)
}

const (
	secretGemini = "gem-SECRET-KEY-aaaa1111bbbb2222"
	secretOpenAI = "oai-SECRET-KEY-cccc3333dddd4444"
)

func newMultiProviderEnv(t *testing.T, b p2Backend, f *fakeProviders) *env {
	t.Helper()
	t.Setenv("HYBRID_ENV", "testing") // the engine only accepts a local endpoint override outside production
	t.Setenv("GEMINI_API_KEY_1", secretGemini)
	t.Setenv("OPENAI_API_KEY_1", secretOpenAI)
	t.Setenv("AI_DEFAULT_PROVIDER", "gemini")
	t.Setenv("AI_OUTPUT_LANGUAGE", "any") // this test feeds English sample questions through the real engine
	t.Setenv("AI_FALLBACK_PROVIDERS", "openai")
	t.Setenv("AI_GEMINI_BASE_URL", f.srv.URL+"/gemini")
	t.Setenv("AI_OPENAI_BASE_URL", f.srv.URL+"/openai")
	t.Setenv("AI_GEMINI_DEFAULT_MODEL", "gemini-e2e")
	t.Setenv("AI_OPENAI_DEFAULT_MODEL", "gpt-e2e")
	reg := testRegistry(t)
	m := realManager(t)
	if failed := m.StartAll(testCtx(t)); len(failed) > 0 {
		t.Fatalf("engines failed to start: %v", failed)
	}
	cfg := testConfig()
	cfg.RequiredEngines = realEngineNames
	cfg.AI.DefaultProvider, cfg.AI.FallbackEnabled, cfg.AI.FallbackProviders = "gemini", true, []string{"openai", "groq"}
	cfg.AI.Providers = map[string]config.AIProvider{"gemini": {Name: "gemini", KeyCount: 1}, "openai": {Name: "openai", KeyCount: 1}, "groq": {Name: "groq"}}
	sched := scheduler.New(m, 2, discard())
	cat := curriculum.NewService(b.c, b.refs)
	gs := generation.New(cat, b.g, sched, reg, discard())
	srv := httptest.NewServer(api.New(api.Deps{Cfg: cfg, Log: discard(), Questions: questionbank.NewMemory(), Manager: m, Scheduler: sched, Contracts: reg, DBInit: "memory",
		Curriculum: cat, Generation: gs, Sets: qsets.New(b.g, cat)}))
	t.Cleanup(srv.Close)
	return &env{t, srv, m, sched, cfg, nil}
}

func TestEndToEndFallbackPartialFailureResumeHealthAndNoKeyLeak(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, _ *curriculum.Service) {
		f := newFakeProviders(t)
		e := newMultiProviderEnv(t, b, f)
		must := func(r resp, status int) map[string]any {
			t.Helper()
			if r.Status != status {
				t.Fatalf("want %d, got %d %s", status, r.Status, r.Raw)
			}
			return r.data()
		}
		var seen []string // every response body the API produced: scanned for keys at the end
		keep := func(r resp) resp { seen = append(seen, string(r.Raw)); return r }

		classes := must(e.get("/api/v1/categories?kind=class", keyAlice), 200)["categories"].([]any)
		class5 := classes[4].(map[string]any)["id"].(string)
		subj := must(e.postJSON("/api/v1/categories", keyAlice, map[string]any{"kind": "subject", "parent_id": class5, "name": "Mathematics"}), 201)["id"].(string)
		chap := must(e.postJSON("/api/v1/categories", keyAlice, map[string]any{"kind": "chapter", "parent_id": subj, "name": "Number Work"}), 201)["id"].(string)
		body := map[string]any{"request_id": "req-multi-0001", "class_id": class5, "subject_id": subj, "chapter_id": chap, "difficulty": 4, "count": 4}

		// ---- Gemini is at its quota, so OpenAI writes the questions; after two answers OpenAI's model "disappears" (an outage a retry cannot fix)
		f.set(2)
		started := must(keep(e.postJSON("/api/v1/generation/jobs", keyAlice, body)), 202)
		jobID := started["job"].(map[string]any)["id"].(string)
		job := waitJob(t, e, jobID)
		if job["status"] != "partial" || job["generated"] != float64(2) || job["requested"] != float64(4) {
			t.Fatalf("two questions were written before the outage: %v", job)
		}
		msg, _ := job["message"].(string)
		for _, want := range []string{"2 of 4", "gemini: rate_limited", "openai: model_not_found"} {
			if !strings.Contains(msg, want) {
				t.Errorf("the job message must say what happened (%q missing): %s", want, msg)
			}
		}
		setID := job["set_id"].(string)
		firstIDs := map[string]bool{}
		for _, q := range must(keep(e.get("/api/v1/qsets/"+setID, keyAlice)), 200)["questions"].([]any) {
			firstIDs[q.(map[string]any)["id"].(string)] = true
		}
		if len(firstIDs) != 2 {
			t.Fatalf("%v", firstIDs)
		}
		// the same request id never starts a second job, even for a job that stopped early
		if again := keep(e.postJSON("/api/v1/generation/jobs", keyAlice, body)); again.Status != 200 || again.data()["already_started"] != true || again.data()["job"].(map[string]any)["id"] != jobID {
			t.Fatalf("%d %s", again.Status, again.Raw)
		}
		// resuming a job that does not exist / is not yours is a plain 404
		if r := e.postJSON("/api/v1/generation/jobs/job-nonexistent/resume", keyAlice, nil); r.Status != 404 {
			t.Fatalf("%d %s", r.Status, r.Raw)
		}
		// without authentication nobody can resume anything
		if r := e.postJSON("/api/v1/generation/jobs/"+jobID+"/resume", "", nil); r.Status != 401 {
			t.Fatalf("%d", r.Status)
		}

		// ---- the outage is over: resume creates ONLY the two missing questions, in the same job and set
		f.set(1 << 30)
		_, openaiBefore := f.calls()
		resumed := must(keep(e.postJSON("/api/v1/generation/jobs/"+jobID+"/resume", keyAlice, nil)), 202)
		if resumed["already_running"] != false || resumed["job"].(map[string]any)["id"] != jobID {
			t.Fatalf("%v", resumed)
		}
		job = waitJob(t, e, jobID)
		if job["status"] != "completed" || job["generated"] != float64(4) || job["resumes"] != float64(1) || job["set_id"] != setID || job["request_id"] != "req-multi-0001" {
			t.Fatalf("%v", job)
		}
		gemKeys, openaiKeys := f.calls()
		if got := len(openaiKeys) - len(openaiBefore); got != 2 {
			t.Fatalf("exactly the 2 missing questions were requested after the resume, not %d", got)
		}
		if len(gemKeys) != 1 {
			t.Fatalf("a key at its quota is parked, not hammered: Gemini was asked %d times", len(gemKeys))
		}
		set := must(keep(e.get("/api/v1/qsets/"+setID, keyAlice)), 200)
		qs := set["questions"].([]any)
		if len(qs) != 4 || set["status"] != "complete" {
			t.Fatalf("%v", set["status"])
		}
		texts := map[string]bool{}
		for i, raw := range qs {
			q := raw.(map[string]any)
			vd := q["verification_details"].(map[string]any)
			if q["number"] != float64(i+1) || q["generation_provider"] != "openai" || q["generation_model"] != "gpt-e2e" || q["verification_status"] != "VERIFIED" || vd["rust"] == nil || vd["cpp"] == nil {
				t.Errorf("question %d: %v", i+1, q)
			}
			if i < 2 && !firstIDs[q["id"].(string)] {
				t.Error("the two questions saved before the outage must be the first two, untouched")
			}
			if texts[q["question_text"].(string)] {
				t.Error("a duplicate question was saved")
			}
			texts[q["question_text"].(string)] = true
		}
		// nothing left to do
		if r := e.postJSON("/api/v1/generation/jobs/"+jobID+"/resume", keyAlice, nil); r.Status != 409 || r.errCode() != "job_not_resumable" {
			t.Fatalf("%d %s", r.Status, r.Raw)
		}

		// ---- provider health: refreshed on request, built without any AI call, never containing a key
		callsBefore := len(f.geminiKey) + len(f.openaiKey)
		keep(e.postJSON("/api/v1/engines/gemini-engine/health", keyAlice, nil))
		st := must(keep(e.get("/api/v1/system/status", keyAlice)), 200)
		if got := len(f.geminiKey) + len(f.openaiKey); got != callsBefore {
			t.Fatalf("a health check must not call any AI provider (%d new requests)", got-callsBefore)
		}
		ai := st["ai"].(map[string]any)
		if ai["default_provider"] != "gemini" || ai["fallback_enabled"] != true || ai["runtime_available"] != true {
			t.Fatalf("%v", ai)
		}
		health := map[string]map[string]any{}
		for _, p := range ai["runtime"].(map[string]any)["providers"].([]any) {
			pm := p.(map[string]any)
			health[pm["provider"].(string)] = pm
		}
		if health["gemini"]["state"] != "rate_limited" || health["gemini"]["usable_key"] != false || health["gemini"]["last_error_category"] != "rate_limited" {
			t.Errorf("gemini: %v", health["gemini"])
		}
		if health["openai"]["state"] != "ready" || health["openai"]["last_success_at"] == nil || health["openai"]["model"] != "gpt-e2e" {
			t.Errorf("openai: %v", health["openai"])
		}
		if health["groq"]["state"] != "not_configured" || health["groq"]["configured"] != false {
			t.Errorf("groq: %v", health["groq"])
		}

		// ---- no key anywhere: not in any API answer, not in anything stored
		jobs, _ := b.g.ListJobs(testCtx(t), teacher, 50)
		stored, _, _ := b.g.SearchQuestions(testCtx(t), teacher, genbank.QFilter{Limit: 100})
		gset, _ := b.g.GetSet(testCtx(t), teacher, setID)
		for _, v := range []any{jobs, stored, gset} {
			raw, _ := json.Marshal(v)
			seen = append(seen, string(raw))
		}
		eng := keep(e.get("/api/v1/engines", keyAlice))
		_ = eng
		for _, body := range seen {
			for _, secret := range []string{secretGemini, secretOpenAI, "SECRET-KEY"} {
				if strings.Contains(body, secret) {
					t.Fatalf("an API key leaked: %s", fmt.Sprint(body[:min(len(body), 300)]))
				}
			}
		}
		f.mu.Lock()
		if len(f.violations) > 0 {
			t.Errorf("the engine sent requests that do not follow the providers' wire formats: %v", f.violations)
		}
		f.mu.Unlock()
		// each provider only ever received its own key
		for _, k := range gemKeys {
			if k != secretGemini {
				t.Fatalf("Gemini received another provider's key")
			}
		}
		for _, k := range openaiKeys {
			if k != secretOpenAI {
				t.Fatalf("OpenAI received another provider's key")
			}
		}
	})
}

// Found while simulating the production layout: an AI_<PROVIDER>_BASE_URL left in the environment is IGNORED in production (the engine
// only ever talks to the official endpoint). That is correct behaviour and must not make the engine "degraded": the orchestrator treats
// a degraded engine as not ready, so /health/ready would answer 503 and Render would take the service out of rotation.
func TestAnIgnoredEndpointOverrideNeverMakesTheAIEngineNotReady(t *testing.T) {
	t.Setenv("HYBRID_ENV", "production")
	t.Setenv("GEMINI_API_KEY_1", "gem-SECRET-KEY-aaaa1111bbbb2222")
	t.Setenv("AI_GEMINI_BASE_URL", "http://127.0.0.1:1")
	t.Setenv("AI_OPENAI_BASE_URL", "https://evil.example/v1")
	m := realManager(t)
	if failed := m.StartAll(testCtx(t)); len(failed) > 0 {
		t.Fatalf("engines failed to start: %v", failed)
	}
	defer m.StopAll(testCtx(t))
	rep, err := m.CheckHealth(testCtx(t), "gemini-engine")
	if err != nil {
		t.Fatal(err)
	}
	if rep.State != "ready" {
		t.Fatalf("an ignored override must leave the engine ready, got %q (%v)", rep.State, rep.Details)
	}
	if left := m.RequiredReady(realEngineNames); len(left) > 0 {
		t.Fatalf("/health/ready would answer 503: %v", left)
	}
	ai, _ := rep.Details["ai"].(map[string]any)
	notices, _ := ai["notices"].([]any)
	if len(notices) != 2 || len(ai["issues"].([]any)) != 0 {
		t.Fatalf("the operator still sees what was ignored: %v", ai)
	}
	for _, n := range notices {
		if !strings.Contains(n.(string), "production") || strings.Contains(n.(string), "SECRET") {
			t.Fatalf("%v", n)
		}
	}
}

// Found by fuzzing every route against real MongoDB: a NUL byte or invalid UTF-8 in a search box reached a MongoDB regular expression and
// came back as HTTP 500 (the in-memory store accepted it, which is why only a real database showed it).
func TestHostileSearchTextIsHandledCleanlyOnEveryBackend(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		e := newMultiProviderEnv(t, b, newFakeProviders(t))
		tr := buildTree(t, svc)
		now := utc(2026, 12, 1, 10, 0)
		const owner = "alice" // the principal behind keyAlice: rows seeded directly must belong to the caller to be visible
		set := genbank.Set{ID: "set-search", Owner: owner, ClassID: tr.Class5.ID, SubjectID: tr.Math5.ID, ChapterID: tr.Fractions.ID, TopicID: tr.Proper.ID, Difficulty: 4,
			RequestedCount: 1, Status: genbank.SetComplete, Version: 1, CreatedAt: now, UpdatedAt: now, Title: "Search set", Counts: genbank.Counts{Total: 1}}
		if err := b.g.CreateSet(testCtx(t), set); err != nil {
			t.Fatal(err)
		}
		q := mkQ(set.ID, 1, tr.Fractions, tr.Proper, tr, 4, genbank.Verified, now, "What is 12 x 7 in the shop?")
		q.Owner = owner
		if err := b.g.InsertQuestion(testCtx(t), q); err != nil {
			t.Fatal(err)
		}
		total := func(path string) int {
			t.Helper()
			r := e.get(path, keyAlice)
			if r.Status != 200 {
				t.Fatalf("%s -> %d %s", path, r.Status, r.Raw)
			}
			n, _ := r.data()["total"].(float64)
			return int(n)
		}
		hostile := []string{"%00", "%ff", "abc%00def", "%E2%82", "%00%ff%00", "%0d%0a%09", "%EF%BF%BD", strings.Repeat("a", 5000), "%00" + strings.Repeat("%ff", 300)}
		for _, ep := range []string{"/api/v1/generated-questions?q=", "/api/v1/categories?q=", "/api/v1/questions?q="} {
			for _, h := range hostile {
				path := ep + h
				if r := e.get(path, keyAlice); r.Status >= 500 || r.Status == 0 {
					t.Errorf("a search box must never cause a server error: %s -> %d", path[:min(len(path), 60)], r.Status)
				}
			}
		}
		// junk is IGNORED, it does not hide real matches: the NUL inside the term is dropped, so the search still finds the question / the category
		if total("/api/v1/generated-questions?q=12%00%20x%20%ff7") != 1 || total("/api/v1/generated-questions?q=shop") != 1 || total("/api/v1/generated-questions?q=nomatchatall") != 0 {
			t.Fatal("search behaviour changed")
		}
		classes := e.get("/api/v1/categories?kind=class", keyAlice).data()["categories"].([]any)
		subj := e.postJSON("/api/v1/categories", keyAlice, map[string]any{"kind": "subject", "parent_id": classes[4].(map[string]any)["id"], "name": "Mathematics"}).data()["id"]
		if r := e.postJSON("/api/v1/categories", keyAlice, map[string]any{"kind": "chapter", "parent_id": subj, "name": "Fractions"}); r.Status != 201 {
			t.Fatalf("%d %s", r.Status, r.Raw)
		}
		if total("/api/v1/categories?q=Frac%00tions") < 1 {
			t.Fatal("a NUL byte in the middle of a category search must not hide the match")
		}
	})
}

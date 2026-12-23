package tests

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/api"
	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/qsets"
	"hybridquestionmaker/orchestrator/internal/questionbank"
	"hybridquestionmaker/orchestrator/internal/scheduler"
)

// fakeGemini is a real HTTP server that speaks the Gemini REST protocol. It is the ONLY fake in the end-to-end test below:
// the Go orchestrator, the Python Gemini engine (real HTTP client, key fallback, validation), the Rust and the C++
// verification engines are the real programs.
type fakeGemini struct {
	srv  *httptest.Server
	mu   sync.Mutex
	keys []string
	n    int
	qs   []map[string]any
}

func newFakeGemini(t *testing.T) *fakeGemini {
	f := &fakeGemini{}
	mk := func(text string, opts [4]string, correct string, check any) map[string]any {
		return map[string]any{"question_text": text, "options": map[string]any{"A": opts[0], "B": opts[1], "C": opts[2], "D": opts[3]}, "correct_option": correct, "explanation": "Worked out step by step.", "check": check}
	}
	f.qs = []map[string]any{
		mk("What is 12 x 7?", [4]string{"74", "84", "94", "82"}, "B", map[string]any{"kind": "value", "expression": "12*7"}),
		mk("A pencil costs 8 rupees. What is the cost of 9 pencils?", [4]string{"62", "72", "82", "92"}, "B", map[string]any{"kind": "value", "expression": "9*8"}),
		mk("Solve for x: 3x + 4 = 19", [4]string{"3", "4", "5", "6"}, "C", map[string]any{"kind": "equation", "equation": "3*x+4=19", "variable": "x"}),
		mk("Who wrote the play Hamlet?", [4]string{"William Shakespeare", "Christopher Marlowe", "Ben Jonson", "John Webster"}, "A", nil),
		mk("What is 15 + 27?", [4]string{"41", "42", "43", "52"}, "A", nil), // the AI is WRONG here: 42 is option B
	}
	f.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		key := r.Header.Get("x-goog-api-key")
		f.mu.Lock()
		f.keys = append(f.keys, key)
		var q map[string]any
		ok := key == "good-key-two"
		if ok {
			q = f.qs[f.n%len(f.qs)]
			f.n++
		}
		f.mu.Unlock()
		w.Header().Set("Content-Type", "application/json")
		if !ok { // the first key is out of quota
			w.WriteHeader(429)
			_, _ = w.Write([]byte(`{"error":{"code":429,"message":"Resource has been exhausted (e.g. check quota)."}}`))
			return
		}
		text, _ := json.Marshal(q)
		_ = json.NewEncoder(w).Encode(map[string]any{"candidates": []any{map[string]any{"content": map[string]any{"parts": []any{map[string]any{"text": string(text)}}}, "finishReason": "STOP"}}})
	}))
	t.Cleanup(f.srv.Close)
	return f
}

func newRealEnv(t *testing.T, b p2Backend, gem *fakeGemini) *env {
	t.Helper()
	t.Setenv("HYBRID_ENV", "testing") // the engine accepts a local endpoint override only outside production
	t.Setenv("GEMINI_API_KEY_1", "exhausted-key-one")
	t.Setenv("GEMINI_API_KEY_2", "good-key-two")
	t.Setenv("AI_GEMINI_BASE_URL", gem.srv.URL)
	t.Setenv("AI_GEMINI_DEFAULT_MODEL", "gemini-e2e")
	t.Setenv("AI_GEMINI_STRUCTURED", "1")
	reg := testRegistry(t)
	m := realManager(t)
	if failed := m.StartAll(testCtx(t)); len(failed) > 0 {
		t.Fatalf("engines failed to start: %v", failed)
	}
	cfg := testConfig()
	cfg.RequiredEngines = realEngineNames
	sched := scheduler.New(m, 2, discard())
	cat := curriculum.NewService(b.c, b.refs)
	gs := generation.New(cat, b.g, sched, reg, discard())
	gs.Verify = true
	srv := httptest.NewServer(api.New(api.Deps{Cfg: cfg, Log: discard(), Questions: questionbank.NewMemory(), Manager: m, Scheduler: sched, Contracts: reg, DBInit: "memory",
		Curriculum: cat, Generation: gs, Sets: qsets.New(b.g, cat)}))
	t.Cleanup(srv.Close)
	return &env{t, srv, m, sched, cfg, nil}
}

func waitJob(t *testing.T, e *env, id string) map[string]any {
	t.Helper()
	deadline := time.Now().Add(90 * time.Second)
	for time.Now().Before(deadline) {
		r := e.get("/api/v1/generation/jobs/"+id, keyAlice)
		if r.Status != 200 {
			t.Fatalf("%d %s", r.Status, r.Raw)
		}
		if s := r.data()["status"]; s != "queued" && s != "running" {
			return r.data()
		}
		time.Sleep(100 * time.Millisecond)
	}
	t.Fatal("the job did not finish")
	return nil
}

func TestEndToEndWithRealEnginesThroughTheHTTPAPI(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, _ *curriculum.Service) {
		gem := newFakeGemini(t)
		e := newRealEnv(t, b, gem)
		must := func(r resp, status int) map[string]any {
			t.Helper()
			if r.Status != status {
				t.Fatalf("want %d, got %d %s", status, r.Status, r.Raw)
			}
			return r.data()
		}
		// protected: no key, no access
		if r := e.get("/api/v1/categories", ""); r.Status != 401 {
			t.Fatalf("unauthenticated: %d", r.Status)
		}
		if r := e.postJSON("/api/v1/generation/jobs", "", map[string]any{}); r.Status != 401 {
			t.Fatal("generation is protected")
		}
		// the categories: classes appear by themselves; the teacher adds the rest
		classes := must(e.get("/api/v1/categories?kind=class", keyAlice), 200)["categories"].([]any)
		if len(classes) != 13 {
			t.Fatalf("%d classes", len(classes))
		}
		class5 := classes[4].(map[string]any)["id"].(string)
		subj := must(e.postJSON("/api/v1/categories", keyAlice, map[string]any{"kind": "subject", "parent_id": class5, "name": "Mathematics"}), 201)["id"].(string)
		chap := must(e.postJSON("/api/v1/categories", keyAlice, map[string]any{"kind": "chapter", "parent_id": subj, "name": "Number Work"}), 201)["id"].(string)
		if r := e.postJSON("/api/v1/categories", keyAlice, map[string]any{"kind": "subject", "parent_id": class5, "name": " mathematics "}); r.Status != 409 || r.errCode() != "duplicate_category" {
			t.Fatalf("%d %s", r.Status, r.Raw)
		}
		// the teacher cannot send a prompt, a question type or anything else: unknown fields are refused
		for _, extra := range []map[string]any{{"prompt": "make it hard"}, {"question_type": "TRUE_FALSE"}, {"instructions": "x"}} {
			body := map[string]any{"request_id": "req-extra001", "class_id": class5, "subject_id": subj, "chapter_id": chap, "difficulty": 5, "count": 1}
			for k, v := range extra {
				body[k] = v
			}
			if r := e.postJSON("/api/v1/generation/jobs", keyAlice, body); r.Status != 400 {
				t.Fatalf("extra field %v: %d %s", extra, r.Status, r.Raw)
			}
		}
		if r := e.postJSON("/api/v1/generation/jobs", keyAlice, map[string]any{"request_id": "req-invalid01", "class_id": class5, "subject_id": subj, "chapter_id": chap, "difficulty": 11, "count": 0}); r.Status != 422 || r.errCode() != "invalid_selection" {
			t.Fatalf("%d %s", r.Status, r.Raw)
		}
		// generate five questions
		start := must(e.postJSON("/api/v1/generation/jobs", keyAlice, map[string]any{"request_id": "req-e2e-0001", "class_id": class5, "subject_id": subj, "chapter_id": chap, "difficulty": 4, "count": 5}), 202)
		jobID := start["job"].(map[string]any)["id"].(string)
		if again := e.postJSON("/api/v1/generation/jobs", keyAlice, map[string]any{"request_id": "req-e2e-0001", "class_id": class5, "subject_id": subj, "chapter_id": chap, "difficulty": 4, "count": 5}); again.Status != 200 || again.data()["already_started"] != true {
			t.Fatalf("a repeated request must not start a second job: %d %s", again.Status, again.Raw)
		}
		job := waitJob(t, e, jobID)
		if job["status"] != "completed" || job["generated"] != float64(5) {
			t.Fatalf("%v", job)
		}
		// Gemini key fallback really happened
		gem.mu.Lock()
		first, sawGood := gem.keys[0], false
		for _, k := range gem.keys {
			sawGood = sawGood || k == "good-key-two"
		}
		gem.mu.Unlock()
		if first != "exhausted-key-one" || !sawGood {
			t.Fatalf("the engine must try key one, hit the quota and fall back to key two: %v", gem.keys)
		}
		setID := job["set_id"].(string)
		set := must(e.get("/api/v1/qsets/"+setID, keyAlice), 200)
		if raw, _ := json.Marshal(set); strings.Contains(string(raw), "exhausted-key-one") || strings.Contains(string(raw), "good-key-two") {
			t.Fatal("an API key leaked into a response")
		}
		qs := set["questions"].([]any)
		want := []struct{ status, final string }{{"VERIFIED", "B"}, {"VERIFIED", "B"}, {"VERIFIED", "C"}, {"UNVERIFIED", ""}, {"NEEDS_REVIEW", ""}}
		for i, w := range want {
			q := qs[i].(map[string]any)
			vd := q["verification_details"].(map[string]any)
			if q["number"] != float64(i+1) || q["verification_status"] != w.status || q["final_verified_answer"] != w.final || q["question_type"] != "MCQ" ||
				vd["rust"] == nil || vd["cpp"] == nil || q["generation_model"] != "gemini-e2e" {
				t.Errorf("question %d: status %v final %v\n%v", i+1, q["verification_status"], q["final_verified_answer"], vd)
			}
		}
		// the wrong AI answer is not hidden and not silently changed
		wrong := qs[4].(map[string]any)
		if wrong["proposed_correct_answer"] != "A" || wrong["answer_key"] != "A" {
			t.Fatalf("the proposed answer is preserved: %v", wrong)
		}
		vd := wrong["verification_details"].(map[string]any)
		rust, cpp := vd["rust"].(map[string]any), vd["cpp"].(map[string]any)
		if rust["verdict"] != "contradicted" || cpp["verdict"] != "contradicted" || rust["computed"] != "42" || cpp["computed"] != "42" || rust["method"] != "text_arithmetic" {
			t.Fatalf("both engines independently computed 42: %v / %v", rust, cpp)
		}
		if h := vd["rust"].(map[string]any)["evidence"]; h == nil {
			t.Fatal("evidence is kept")
		}
		// category-wise search through the API
		search := func(q string) map[string]any { return must(e.get("/api/v1/generated-questions?"+q, keyAlice), 200) }
		if s := search(fmt.Sprintf("class_id=%s&subject_id=%s&chapter_id=%s", class5, subj, chap)); s["total"] != float64(5) {
			t.Fatalf("%v", s["total"])
		}
		if s := search(fmt.Sprintf("class_id=%s&subject_id=%s&chapter_id=%s&difficulty=4&status=VERIFIED", class5, subj, chap)); s["total"] != float64(3) {
			t.Fatalf("filters work together: %v", s["total"])
		}
		if s := search("difficulty=5"); s["total"] != float64(0) || len(s["questions"].([]any)) != 0 {
			t.Fatal("empty result")
		}
		other := must(e.postJSON("/api/v1/categories", keyAlice, map[string]any{"kind": "chapter", "parent_id": subj, "name": "Another chapter"}), 201)["id"].(string)
		if s := search("chapter_id=" + other); s["total"] != float64(0) {
			t.Fatal("a category filter never returns every question")
		}
		today := must(e.get("/api/v1/meta/time", ""), 200)["ist_date"].(string)
		if s := search("created_from=" + today + "&created_to=" + today); s["total"] != float64(5) {
			t.Fatalf("created today (IST) %s: %v", today, s["total"])
		}
		if r := e.get("/api/v1/generated-questions?created_from=11-12-2026", keyAlice); r.Status != 400 {
			t.Fatal("bad dates are rejected")
		}
		if r := e.get("/api/v1/generated-questions?status=GREAT", keyAlice); r.Status != 400 {
			t.Fatal("bad status is rejected")
		}
		// renaming the chapter keeps everything findable
		must(e.send("PATCH", "/api/v1/categories/"+chap, keyAlice, map[string]any{"name": "Renamed chapter"}), 200)
		if s := search("chapter_id=" + chap); s["total"] != float64(5) {
			t.Fatal("rename broke the references")
		}
		if cat := must(e.get("/api/v1/categories/"+chap, keyAlice), 200); cat["question_count"] != float64(5) || cat["name"] != "Renamed chapter" {
			t.Fatalf("%v", cat)
		}
		if r := e.do("DELETE", "/api/v1/categories/"+chap+"?confirm=true", keyAlice, nil, nil); r.Status != 409 || r.errCode() != "category_in_use" {
			t.Fatalf("a category with questions cannot be deleted: %d %s", r.Status, r.Raw)
		}
		// tests: no answers before submission, score after
		attempt := must(e.postJSON("/api/v1/qsets/"+setID+"/tests", keyAlice, nil), 201)
		if raw, _ := json.Marshal(attempt); strings.Contains(string(raw), "answer_key") || strings.Contains(string(raw), "explanation") || strings.Contains(string(raw), "Worked out") {
			t.Fatalf("test mode leaks answers: %s", raw)
		}
		tq := attempt["questions"].([]any)
		for i, ans := range []string{"B", "B", "C", "A", "A"} { // the last one agrees with the (wrong) proposed answer A
			must(e.send("PUT", "/api/v1/tests/"+attempt["id"].(string)+"/answers", keyAlice, map[string]any{"question_id": tq[i].(map[string]any)["id"], "option": ans}), 200)
		}
		res := must(e.postJSON("/api/v1/tests/"+attempt["id"].(string)+"/submit", keyAlice, nil), 200)["result"].(map[string]any)
		if res["correct"] != float64(5) || res["percent"] != float64(100) {
			t.Fatalf("scored with the stored key: %v", res)
		}
		// the teacher corrects the key of the wrong question: the change is recorded
		fix := must(e.send("PATCH", "/api/v1/generated-questions/"+wrong["id"].(string)+"/review", keyAlice, map[string]any{"action": "set_answer", "answer": "B"}), 200)
		hist := fix["answer_history"].([]any)
		if fix["answer_key"] != "B" || fix["proposed_correct_answer"] != "A" || len(hist) != 1 || hist[0].(map[string]any)["from"] != "A" || hist[0].(map[string]any)["to"] != "B" {
			t.Fatalf("%v", fix)
		}
		// another teacher cannot see any of it
		if r := e.get("/api/v1/qsets/"+setID, keyBob); r.Status != 404 {
			t.Fatalf("authorisation: %d", r.Status)
		}
		if r := e.get("/api/v1/generation/jobs/"+jobID, keyBob); r.Status != 404 {
			t.Fatal("jobs are private")
		}
		// the public task endpoint still refuses business operations (only the orchestrator workflow may run them)
		for _, op := range []string{"question.generate", "answer.verify"} {
			if r := e.postJSON("/api/v1/tasks", keyAlice, map[string]any{"engine": "gemini-engine", "operation": op}); r.Status != 422 || r.errCode() != "phase_boundary" {
				t.Fatalf("%s: %d %s", op, r.Status, r.Raw)
			}
		}
		// the system status shows the Phase 2 operations and the engines without secrets
		st := must(e.get("/api/v1/system/status", keyAlice), 200)
		if raw, _ := json.Marshal(st); strings.Contains(string(raw), "good-key-two") || strings.Contains(string(raw), "exhausted-key-one") {
			t.Fatal("status leaks keys")
		}
	})
}

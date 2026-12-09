package tests

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
)

// ---- helpers ------------------------------------------------------------------------------------------------------------------

func mcqResult(t *testing.T, e *env, sess, id string) map[string]any {
	t.Helper()
	jr := e.get("/api/v1/jobs/"+id, sess).data()
	m, _ := jr["result"].(map[string]any)["mcq"].(map[string]any)
	if m == nil {
		t.Fatalf("no mcq summary: %v", jr)
	}
	return m
}

func byPrefix(qs []map[string]any, prefix string) map[string]any {
	for _, q := range qs {
		if strings.HasPrefix(q["question_text"].(string), prefix) {
			return q
		}
	}
	return nil
}

// fakeOpenAI answers like an OpenAI-compatible provider. mode "ok" returns one valid MCQ per call, "down" returns HTTP 500.
type fakeOpenAI struct {
	mu        sync.Mutex
	mode      string
	calls     int
	n         int
	failAfter int // -1 = never; otherwise HTTP 500 once this many calls succeeded
	srv       *httptest.Server
}

func newFakeOpenAI(t *testing.T) *fakeOpenAI {
	f := &fakeOpenAI{mode: "ok", failAfter: -1}
	f.srv = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		f.mu.Lock()
		defer f.mu.Unlock()
		f.calls++
		if f.mode == "down" || (f.failAfter >= 0 && f.n >= f.failAfter) {
			w.WriteHeader(500)
			_, _ = w.Write([]byte(`{"error":{"message":"overloaded"}}`))
			return
		}
		f.n++
		q := map[string]any{"question_text": fmt.Sprintf("Question number %d: 2 + %d = ?", f.n, f.n), "options": []string{"1", "2", "3", fmt.Sprint(2 + f.n)}, "correct_option": nil,
			"subject": "Mathematics", "topic": "Arithmetic", "difficulty": "easy", "requires_image": false, "source_kind": "converted", "answer_in_source": false,
			"source_number": f.n, "source_page_id": 1}
		content, _ := json.Marshal(map[string]any{"questions": []any{q}})
		_ = json.NewEncoder(w).Encode(map[string]any{"model": "m", "choices": []any{map[string]any{"message": map[string]any{"role": "assistant", "content": string(content)}}},
			"usage": map[string]any{"prompt_tokens": 100, "completion_tokens": 20}})
	}))
	t.Cleanup(f.srv.Close)
	return f
}

func (f *fakeOpenAI) set(mode string)    { f.mu.Lock(); f.mode = mode; f.mu.Unlock() }
func (f *fakeOpenAI) setFailAfter(n int) { f.mu.Lock(); f.failAfter = n; f.mu.Unlock() }
func (f *fakeOpenAI) count() int         { f.mu.Lock(); defer f.mu.Unlock(); return f.calls }

// ---- tests --------------------------------------------------------------------------------------------------------------------

// Origin, answer record and processing status survive the whole chain (Python -> Go -> store -> API); nothing is relabelled "generated".
func TestPhase4_OriginAnswerRecordAndStatusAcrossTheChain(t *testing.T) {
	t.Setenv("AI_PROVIDER", "local")
	t.Setenv("AI_FALLBACK_PROVIDERS", "")
	e := realEnv(t, nil)
	sess := e.session("teacher-1")
	id := jobID(t, e.postUpload(sess, map[string]any{"mcq": map[string]any{}}, upload{name: "paper.pdf", content: makePDF(t, []string{paperText})}))
	if job := e.wait(id, sess); job["status"] != "succeeded" {
		t.Fatalf("%v", job)
	}
	m := mcqResult(t, e, sess, id)
	if m["status"] != "complete" || fmt.Sprint(m["providers_used"]) != "[local]" || m["api_calls"].(float64) != 0 {
		t.Fatalf("summary: %v", m)
	}
	if !strings.Contains(fmt.Sprint(m["notices"]), "basic_reading_used") {
		t.Fatalf("the teacher must be told that only basic reading was used: %v", m["notices"])
	}
	qs := questionsOf(t, e, sess, m["set_id"].(string))
	for _, q := range qs {
		if q["origin"] != "extracted" {
			t.Errorf("origin must stay 'extracted' (was %v)", q["origin"])
		}
		if q["ai_level"] != "basic" || q["ai_provider"] != "local" {
			t.Errorf("a rule-based result must never be labelled as AI: %v %v", q["ai_provider"], q["ai_level"])
		}
	}
	q1 := byPrefix(qs, "If x + 3 = 7")
	if q1["answer_source"] != "source_inline" || q1["source_answer_found"] != true || q1["answer_match_status"] != "matched" {
		t.Fatalf("answer printed in the PDF must be recorded as a SOURCE answer, not 'unverified': %v", q1)
	}
	if q1["answer_verified"] != true || q1["verification_method"] != "sympy_equation" || q1["answer_status"] != "independently_verified" {
		t.Fatalf("x + 3 = 7 is checkable by SymPy: %v", q1)
	}
	if q1["processing_status"] != "needs_review" { // basic reading: the teacher still looks once
		t.Fatalf("processing_status: %v", q1["processing_status"])
	}
	if q2 := byPrefix(qs, "Find the area"); q2["processing_status"] != "waiting_for_image" || q2["importable"] != false {
		t.Fatalf("a question whose figure is missing is never ready: %v", q2)
	}
	q3 := byPrefix(qs, "What is the square")
	if q3["answer_status"] != "no_source_answer" || q3["correct_option"] != nil {
		t.Fatalf("no answer in the source -> stays empty: %v", q3)
	}

	// the teacher's own decisions are recorded as such and are never overwritten
	p := e.patch("/api/v1/questions/"+q3["id"].(string), sess, map[string]any{"correct_option": "B", "subject": "Maths", "teacher_reviewed": true})
	if p.Status != 200 {
		t.Fatalf("%s", p.Raw)
	}
	d := p.data()
	if d["answer_source"] != "teacher" || d["answer_verified"] != false || d["answer_status"] != "teacher_confirmed" || d["metadata_source"] != "teacher" || d["origin"] != "extracted" {
		t.Fatalf("teacher edit: %v", d)
	}
	if d["processing_status"] != "ready" || d["importable"] != true {
		t.Fatalf("an answered, reviewed question is ready: %v", d)
	}
}

// A document processed only in part is never reported as Succeeded; Retry continues with the missing parts only, in the SAME set, without duplicates.
func TestPhase4_PartialProcessingIsReportedAndRetryResumesOnlyTheMissingChunks(t *testing.T) {
	f := newFakeOpenAI(t)
	f.failAfter = 1 // the provider answers the first part, then is down
	t.Setenv("AI_PROVIDER", "compat")
	t.Setenv("AI_FALLBACK_PROVIDERS", "")
	t.Setenv("AI_COMPAT_BASE_URL", f.srv.URL)
	t.Setenv("AI_COMPAT_MODELS", "m")
	t.Setenv("COMPAT_API_KEY_1", "k")
	t.Setenv("AI_CHUNK_CHARS", "1000")
	t.Setenv("AI_RETRY_BASE_S", "0")
	t.Setenv("AI_MAX_RETRIES", "0")
	t.Setenv("AI_KEYPOOL_STATE", t.TempDir()+"/pool.json")
	e := realEnv(t, nil)
	sess := e.session("teacher-1")
	var lines []string
	for i := 0; i < 14; i++ {
		lines = append(lines, fmt.Sprintf("filler line %02d of the page used to force separate chunks ok", i))
	}
	page := strings.Join(lines, "\n")
	pages := []string{"1. first page\n" + page, "2. second page\n" + page, "3. third page\n" + page}
	id := jobID(t, e.postUpload(sess, map[string]any{"mcq": map[string]any{}}, upload{name: "long.pdf", content: makePDF(t, pages)}))
	job := e.wait(id, sess)

	if job["status"] == "succeeded" {
		t.Fatalf("a partly processed document must NEVER be reported as succeeded: %v", job["status"])
	}
	if job["status"] != "failed" || job["error"].(map[string]any)["code"] != "partial_processing" {
		t.Fatalf("expected failed/partial_processing: %v", job["error"])
	}
	m := mcqResult(t, e, sess, id)
	setID := m["set_id"].(string)
	if m["status"] != "partial" || m["chunks_done"].(float64) != 1 || m["chunks_total"].(float64) != 3 || m["pending_pages"] == "" {
		t.Fatalf("summary: %v", m)
	}
	if !strings.Contains(fmt.Sprint(m["notices"]), "partial_processing") {
		t.Fatalf("notices: %v", m["notices"])
	}
	set := e.get("/api/v1/question-sets/"+setID, sess).data()
	if set["status"] != "partial" {
		t.Fatalf("set status: %v", set["status"])
	}
	chunks := set["chunks"].([]any)
	if len(chunks) != 3 || chunks[0].(map[string]any)["status"] != "done" || chunks[1].(map[string]any)["status"] == "done" {
		t.Fatalf("every chunk must be recorded with its pages: %v", chunks)
	}
	if got := len(questionsOf(t, e, sess, setID)); got != 1 {
		t.Fatalf("questions found before the outage stay saved: %d", got)
	}
	callsBefore := f.count()

	// the provider recovers; Retry sends ONLY the two missing parts and fills the same set
	f.setFailAfter(-1)
	r := e.postJSON("/api/v1/jobs/"+id+"/retry", sess, nil)
	if r.Status != 202 && r.Status != 200 {
		t.Fatalf("retry: %d %s", r.Status, r.Raw)
	}
	id2 := jobID(t, r)
	if job2 := e.wait(id2, sess); job2["status"] != "succeeded" {
		t.Fatalf("retry should complete: %v", job2["error"])
	}
	if sent := f.count() - callsBefore; sent != 2 {
		t.Fatalf("only the 2 missing parts may be sent again (sent %d)", sent)
	}
	m2 := mcqResult(t, e, sess, id2)
	if m2["set_id"] != setID || m2["status"] != "complete" || m2["resumed"] != true {
		t.Fatalf("resume summary: %v", m2)
	}
	if got := len(questionsOf(t, e, sess, setID)); got != 3 {
		t.Fatalf("1 saved + 2 resumed = 3 questions, no duplicates: %d", got)
	}
	if e.get("/api/v1/question-sets/"+setID, sess).data()["status"] != "complete" {
		t.Fatal("set must now be complete")
	}
}

// The same question found again (another upload) is not stored twice, and its new source stays on the question that exists.
func TestPhase4_DuplicateAcrossUploadsKeepsEverySourceReference(t *testing.T) {
	t.Setenv("AI_PROVIDER", "local")
	t.Setenv("AI_FALLBACK_PROVIDERS", "")
	e := realEnv(t, nil)
	sess := e.session("teacher-1")
	one := jobID(t, e.postUpload(sess, map[string]any{"mcq": map[string]any{}}, upload{name: "paper-a.pdf", content: makePDF(t, []string{paperText})}))
	e.wait(one, sess)
	two := jobID(t, e.postUpload(sess, map[string]any{"mcq": map[string]any{}}, upload{name: "paper-b.pdf", content: makePDF(t, []string{paperText})}))
	e.wait(two, sess)
	m2 := mcqResult(t, e, sess, two)
	if m2["counts"].(map[string]any)["total"].(float64) != 0 || m2["counts"].(map[string]any)["duplicates_skipped"].(float64) != 3 {
		t.Fatalf("second upload: %v", m2["counts"])
	}
	first := questionsOf(t, e, sess, mcqResult(t, e, sess, one)["set_id"].(string))
	seen := byPrefix(first, "If x + 3 = 7")["also_found_in"].([]any)
	if len(seen) != 1 || seen[0].(map[string]any)["file_name"] != "paper-b.pdf" {
		t.Fatalf("the second PDF must stay on record: %v", seen)
	}
}

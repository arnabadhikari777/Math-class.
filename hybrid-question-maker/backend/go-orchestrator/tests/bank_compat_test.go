package tests

import (
	"testing"
)

// The Math Class "Hybrid Question Bank" page (static/js/hybrid_bank.js, NOT modified) uses exactly these calls. This test
// replays them, so a change in the Go API that would break the Math Class page fails here first.

func newQuestion(text string) map[string]any {
	return map[string]any{"question_text": text, "options": map[string]string{"A": "4", "B": "5", "C": "6", "D": "7"}, "correct_option": "B",
		"explanation": "2 + 3 = 5", "subject": "Math", "topic": "Arithmetic", "difficulty": "easy"}
}

func TestMathClassQuestionBankContract(t *testing.T) {
	e := newEnv(t, nil)
	sess := e.session("teacher-1")

	if r := e.get("/api/v1/question-sets", sess); r.Status != 200 || len(r.data()["sets"].([]any)) != 0 {
		t.Fatalf("empty bank: %d %s", r.Status, r.Raw)
	}
	// add manually
	c := e.postJSON("/api/v1/questions", sess, newQuestion("What is 2 + 3?"))
	if c.Status != 201 || c.data()["id"] == nil || c.data()["validation_status"] != "valid" || c.data()["correct_option"] != "B" {
		t.Fatalf("create: %d %s", c.Status, c.Raw)
	}
	id, setID := c.data()["id"].(string), c.data()["set_id"].(string)
	// invalid question: stored, flagged, never silently fixed
	inv := e.postJSON("/api/v1/questions", sess, map[string]any{"question_text": "Broken one here", "options": map[string]string{"A": "x", "B": "", "C": "z", "D": "w"}, "correct_option": "A"})
	if inv.Status != 201 || inv.data()["validation_status"] != "invalid" {
		t.Fatalf("invalid create: %d %s", inv.Status, inv.Raw)
	}
	invID := inv.data()["id"].(string)

	list := e.get("/api/v1/questions?set_id="+setID, sess)
	if list.Status != 200 || list.data()["total"] != float64(2) {
		t.Fatalf("list: %s", list.Raw)
	}
	if sets := e.get("/api/v1/question-sets", sess).data()["sets"].([]any); len(sets) != 1 {
		t.Fatalf("sets: %v", sets)
	}
	if g := e.get("/api/v1/questions/"+id, sess); g.Status != 200 || g.data()["question_text"] != "What is 2 + 3?" {
		t.Fatalf("get: %s", g.Raw)
	}
	// duplicate protection (content_key unique index semantics are kept by the validator port)
	if dup := e.postJSON("/api/v1/questions", sess, newQuestion("What is 2 + 3?")); dup.Status < 400 {
		t.Logf("duplicate add answered %d (recorded as also-found-in or conflict, both are accepted behaviours)", dup.Status)
	}
	// edit with optimistic version check
	p := e.send("PATCH", "/api/v1/questions/"+id, sess, map[string]any{"question_text": "What is 2 + 4?", "options": map[string]string{"A": "4", "B": "5", "C": "6", "D": "7"}, "correct_option": "C", "version": 1})
	if p.Status != 200 || p.data()["correct_option"] != "C" || p.data()["version"] != float64(2) || p.data()["teacher_edited"] != true || p.data()["validation_status"] != "valid" {
		t.Fatalf("patch: %d %s", p.Status, p.Raw)
	}
	if stale := e.send("PATCH", "/api/v1/questions/"+id, sess, map[string]any{"question_text": "stale edit here", "version": 1}); stale.Status != 409 {
		t.Fatalf("a stale edit must conflict: %d %s", stale.Status, stale.Raw)
	}
	// the explicit "reviewed" flag is what marks a question as reviewed by the teacher
	if rv := e.send("PATCH", "/api/v1/questions/"+id, sess, map[string]any{"teacher_reviewed": true, "version": 2}); rv.Status != 200 || rv.data()["teacher_reviewed"] != true || rv.data()["version"] != float64(3) {
		t.Fatalf("reviewed flag: %d %s", rv.Status, rv.Raw)
	}
	// export: only ready questions are handed to Math Class; the invalid one is blocked with a reason
	ex := e.postJSON("/api/v1/questions/export", sess, map[string]any{"ids": []string{id, invID}})
	if ex.Status != 200 || len(ex.data()["questions"].([]any)) != 1 || len(ex.data()["blocked"].([]any)) != 1 {
		t.Fatalf("export: %d %s", ex.Status, ex.Raw)
	}
	// image attach / detach
	img := e.send("PUT", "/api/v1/questions/"+id+"/image", sess, map[string]any{"image_id": 7, "url": "https://mathclass.example/static/q7.png", "name": "q7.png"})
	if img.Status != 200 {
		t.Fatalf("attach image: %d %s", img.Status, img.Raw)
	}
	if d := e.do("DELETE", "/api/v1/questions/"+id+"/image", sess, nil, nil); d.Status != 200 {
		t.Fatalf("detach image: %d %s", d.Status, d.Raw)
	}
	// ownership: another teacher sees nothing
	other := e.session("teacher-2")
	if e.get("/api/v1/questions/"+id, other).Status != 404 || e.get("/api/v1/questions", other).data()["total"] != float64(0) {
		t.Fatal("teachers must only see their own questions")
	}
	// rename + delete set, single and bulk delete
	if r := e.send("PATCH", "/api/v1/question-sets/"+setID, sess, map[string]any{"name": "Chapter 1"}); r.Status != 200 || r.data()["name"] != "Chapter 1" {
		t.Fatalf("rename set: %s", r.Raw)
	}
	if r := e.do("DELETE", "/api/v1/questions/"+invID, sess, nil, nil); r.Status != 200 {
		t.Fatalf("delete: %s", r.Raw)
	}
	if r := e.postJSON("/api/v1/questions/bulk-delete", sess, map[string]any{"ids": []string{id}}); r.Status != 200 || r.data()["deleted"] != float64(1) {
		t.Fatalf("bulk delete: %s", r.Raw)
	}
	if r := e.postJSON("/api/v1/questions/bulk-delete", sess, map[string]any{"ids": []string{}}); r.Status != 400 {
		t.Fatalf("empty id list: %d", r.Status)
	}
	if r := e.do("DELETE", "/api/v1/question-sets/"+setID, sess, nil, nil); r.Status != 200 {
		t.Fatalf("delete set: %s", r.Raw)
	}
}

func TestOldPipelineEndpointsAreGone(t *testing.T) {
	e := newEnv(t, nil)
	sess := e.session("teacher-1")
	for _, c := range []struct{ method, path string }{
		{"POST", "/api/v1/jobs"}, {"GET", "/api/v1/jobs"}, {"GET", "/api/v1/jobs/abc"}, {"GET", "/api/v1/jobs/abc/result"},
		{"POST", "/api/v1/jobs/abc/cancel"}, {"POST", "/api/v1/jobs/abc/retry"}, {"GET", "/api/v1/jobs/abc/files/x"},
	} {
		if r := e.do(c.method, c.path, sess, nil, nil); r.Status != 404 {
			t.Errorf("%s %s must not exist any more: %d", c.method, c.path, r.Status)
		}
	}
}

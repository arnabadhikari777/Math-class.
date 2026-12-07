package tests

import (
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/config"
)

func launchToken(sub string, mod func(*auth.Claims)) string {
	now := time.Now()
	c := auth.Claims{Iss: "math-class", Aud: "hybrid-question-maker", Sub: sub, Name: "Teacher " + sub, Typ: auth.TypLaunch, Iat: now.Unix(), Exp: now.Add(60 * time.Second).Unix(), Jti: auth.RandomID(18)}
	if mod != nil {
		mod(&c)
	}
	return auth.Sign([]byte(ssoSecret), c)
}

func (e *env) session(sub string) string {
	e.t.Helper()
	r := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": launchToken(sub, nil)})
	if r.Status != 200 {
		e.t.Fatalf("exchange: %d %s", r.Status, r.Raw)
	}
	return r.data()["session_token"].(string)
}

func (e *env) patch(path, key string, v any) resp {
	b, _ := json.Marshal(v)
	return e.do("PATCH", path, key, strings.NewReader(string(b)), map[string]string{"Content-Type": "application/json"})
}
func (e *env) put(path, key string, v any) resp {
	b, _ := json.Marshal(v)
	return e.do("PUT", path, key, strings.NewReader(string(b)), map[string]string{"Content-Type": "application/json"})
}

// ---------------- single sign-on ----------------

func TestSSOExchangeAndSession(t *testing.T) {
	e := realEnv(t, nil)
	tok := launchToken("teacher-1", nil)
	r := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tok})
	if r.Status != 200 || r.data()["session_token"] == nil || r.data()["teacher"].(map[string]any)["id"] != "teacher-1" {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
	sess := r.data()["session_token"].(string)
	if me := e.get("/api/v1/auth/me", sess); me.Status != 200 || me.data()["id"] != "teacher-1" {
		t.Fatalf("me: %s", me.Raw)
	}
	if again := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tok}); again.Status != 401 || again.errCode() != "invalid_token" {
		t.Fatalf("a launch token must work once: %d %s", again.Status, again.Raw)
	}
	bad := map[string]string{
		"expired":        launchToken("t", func(c *auth.Claims) { c.Iat -= 600; c.Exp -= 600 }),
		"wrong audience": launchToken("t", func(c *auth.Claims) { c.Aud = "somebody-else" }),
		"wrong issuer":   launchToken("t", func(c *auth.Claims) { c.Iss = "evil" }),
		"long lived":     launchToken("t", func(c *auth.Claims) { c.Exp = c.Iat + 7200 }),
		"session reused": sess,
		"garbage":        "eyJhbGciOiJub25lIn0.e30.",
	}
	for name, tk := range bad {
		if x := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tk}); x.Status != 401 {
			t.Errorf("%s: expected 401, got %d", name, x.Status)
		}
	}
	if e.get("/api/v1/questions", "eyJhbGciOiJIUzI1NiJ9.e30.xx").Status != 401 || e.get("/api/v1/questions", "").Status != 401 {
		t.Error("forged or missing credentials must be 401")
	}
	// a session token signed with the SSO secret (wrong secret) is refused
	forged := auth.Sign([]byte(ssoSecret), auth.Claims{Iss: "hybrid-question-maker", Aud: "hybrid-api", Sub: "teacher-1", Typ: auth.TypSession, Iat: time.Now().Unix(), Exp: time.Now().Add(time.Hour).Unix()})
	if e.get("/api/v1/auth/me", forged).Status != 401 {
		t.Error("a session forged with the launch secret must be refused")
	}
	if rf := e.postJSON("/api/v1/auth/session/refresh", sess, nil); rf.Status != 200 || rf.data()["session_token"] == nil {
		t.Fatalf("refresh: %s", rf.Raw)
	}
	if rf := e.postJSON("/api/v1/auth/session/refresh", keyAlice, nil); rf.Status != 400 {
		t.Fatalf("an API key cannot be refreshed: %d", rf.Status)
	}
}

func TestSSOReplayAcrossConcurrentRequests(t *testing.T) {
	e := realEnv(t, nil)
	tok := launchToken("teacher-1", nil)
	results := make(chan int, 8)
	for i := 0; i < 8; i++ {
		go func() { results <- e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": tok}).Status }()
	}
	okCount := 0
	for i := 0; i < 8; i++ {
		if <-results == 200 {
			okCount++
		}
	}
	if okCount != 1 {
		t.Fatalf("exactly one concurrent exchange may succeed, got %d", okCount)
	}
}

func TestSSONotConfigured(t *testing.T) {
	e := realEnv(t, func(c *config.Config) { c.SSOSecret = "" })
	if r := e.postJSON("/api/v1/auth/sso/exchange", "", map[string]any{"token": "x"}); r.Status != 503 {
		t.Fatalf("%d", r.Status)
	}
}

// ---------------- option validation ----------------

func TestMCQOptionValidation(t *testing.T) {
	e := realEnv(t, nil)
	pdf := upload{name: "a.pdf", content: makePDF(t, []string{"1. 2+2 = ?\nA) 3\nB) 4\nC) 5\nD) 6\nAns: B"})}
	cases := map[string]map[string]any{
		"unknown key":      {"mcq": map[string]any{"prompt": "x"}},
		"not an object":    {"mcq": "yes"},
		"too long":         {"mcq": map[string]any{"instructions": strings.Repeat("x", 1600)}},
		"with ai":          {"mcq": map[string]any{}, "ai": map[string]any{"operation": "understand_question"}},
		"instructions num": {"mcq": map[string]any{"instructions": 5}},
	}
	for name, o := range cases {
		if r := e.postUpload(keyAlice, o, pdf); r.Status != 400 {
			t.Errorf("%s: expected 400 got %d %s", name, r.Status, r.Raw)
		}
	}
}

// ---------------- the whole automatic workflow with the real engines ----------------

func makePDF(t *testing.T, pages []string) []byte {
	t.Helper()
	dir := t.TempDir()
	out := filepath.Join(dir, "p.pdf")
	script := `
import sys, json, pymupdf
pages = json.loads(sys.argv[2])
doc = pymupdf.open()
for text in pages:
    pg = doc.new_page()
    y = 72
    for line in text.split("\n"):
        pg.insert_text((72, y), line, fontsize=12)
        y += 18
doc.save(sys.argv[1])
`
	b, _ := json.Marshal(pages)
	if o, err := exec.Command("python3", "-c", script, out, string(b)).CombinedOutput(); err != nil {
		t.Fatalf("pdf: %v %s", err, o)
	}
	data, _ := os.ReadFile(out)
	return data
}

const paperText = `1. If x + 3 = 7 then x = ?
(a) 2 (b) 3 (c) 4 (d) 5
Ans: C
2. Find the area of the triangle shown in the figure.
A) 10
B) 12
C) 14
D) 16
Ans: B
3. What is the square of 12?
A) 124
B) 144
C) 164
D) 184`

func questionsOf(t *testing.T, e *env, key, setID string) []map[string]any {
	t.Helper()
	r := e.get("/api/v1/questions?limit=100&set_id="+setID, key)
	if r.Status != 200 {
		t.Fatalf("list: %d %s", r.Status, r.Raw)
	}
	var out []map[string]any
	for _, q := range r.data()["questions"].([]any) {
		out = append(out, q.(map[string]any))
	}
	return out
}

func TestAutomaticWorkflowPDFToQuestionBank(t *testing.T) {
	t.Setenv("AI_PROVIDER", "local") // no API keys in tests: the offline provider extracts verbatim
	t.Setenv("AI_FALLBACK_PROVIDERS", "")
	e := realEnv(t, nil)
	sess := e.session("teacher-1")
	pdf := upload{name: "paper.pdf", content: makePDF(t, []string{paperText})}

	// 1. upload with NO instructions: everything runs from the built-in rules
	r := e.postUpload(sess, map[string]any{"mcq": map[string]any{}}, pdf)
	id := jobID(t, r)
	job := e.wait(id, sess)
	if job["status"] != "succeeded" {
		t.Fatalf("job: %v", job)
	}
	res := e.result(id, sess)
	_ = res
	jr := e.get("/api/v1/jobs/"+id, sess).data()
	mcq := jr["result"].(map[string]any)["mcq"].(map[string]any)
	setID := mcq["set_id"].(string)
	counts := mcq["counts"].(map[string]any)
	if counts["total"].(float64) != 3 {
		t.Fatalf("expected 3 questions: %v", mcq)
	}
	steps := fmt.Sprint(jr["progress"])
	for _, want := range []string{"ai:extract_mcqs", "validate_mcqs", "save_questions"} {
		if !strings.Contains(steps, want) {
			t.Errorf("missing step %s", want)
		}
	}

	qs := questionsOf(t, e, sess, setID)
	find := func(prefix string) map[string]any {
		for _, q := range qs {
			if strings.HasPrefix(q["question_text"].(string), prefix) {
				return q
			}
		}
		return nil
	}
	q1 := find("If x + 3 = 7")
	if q1 == nil || q1["correct_option"] != "C" || q1["options"].(map[string]any)["C"] != "4" || q1["validation_status"] != "needs_review" {
		t.Fatalf("q1 (rule-based extraction is low confidence -> teacher review): %v", q1)
	}
	q2 := find("Find the area")
	if q2["requires_image"] != true || q2["image_requirement_note"] != "Image Required" {
		t.Fatalf("q2 must say Image Required: %v", q2)
	}
	q3 := find("What is the square")
	if q3["correct_option"] != nil {
		t.Fatalf("an answer the paper does not give must stay empty, never guessed: %v", q3["correct_option"])
	}
	src := q1["source"].(map[string]any)
	if src["file_name"] != "paper.pdf" || src["page_number"].(float64) != 1 {
		t.Fatalf("source reference: %v", src)
	}

	// 2. nothing questionable can go to a test yet
	ids := []string{q1["id"].(string), q2["id"].(string), q3["id"].(string)}
	ex := e.postJSON("/api/v1/questions/export", sess, map[string]any{"ids": ids})
	if ex.Status != 200 || len(ex.data()["questions"].([]any)) != 0 || len(ex.data()["blocked"].([]any)) != 3 {
		t.Fatalf("export must hold everything back until reviewed: %s", ex.Raw)
	}

	// 3. teacher approves q1 (confidence note accepted), picks an answer for q3, uploads the image for q2
	p1 := e.patch("/api/v1/questions/"+ids[0], sess, map[string]any{"teacher_reviewed": true})
	if p1.Status != 200 || p1.data()["validation_status"] != "valid" || p1.data()["version"].(float64) != 2 {
		t.Fatalf("approve: %s", p1.Raw)
	}
	p3 := e.patch("/api/v1/questions/"+ids[2], sess, map[string]any{"correct_option": "B", "teacher_reviewed": true, "explanation": "12 x 12 = 144"})
	if p3.Status != 200 || p3.data()["validation_status"] != "valid" || p3.data()["teacher_edited"] != true {
		t.Fatalf("edit q3: %s", p3.Raw)
	}
	if bad := e.patch("/api/v1/questions/"+ids[2], sess, map[string]any{"options": map[string]string{"A": "1", "B": "2", "C": "3"}}); bad.Status != 200 || bad.data()["validation_status"] != "invalid" {
		t.Fatalf("incomplete options must be flagged invalid, not rejected silently: %s", bad.Raw)
	}
	if stale := e.patch("/api/v1/questions/"+ids[2], sess, map[string]any{"version": 1, "explanation": "x"}); stale.Status != 409 {
		t.Fatalf("stale edit must conflict: %d", stale.Status)
	}
	e.patch("/api/v1/questions/"+ids[2], sess, map[string]any{"options": map[string]string{"A": "124", "B": "144", "C": "164", "D": "184"}, "teacher_reviewed": true})

	e2 := e.patch("/api/v1/questions/"+ids[1], sess, map[string]any{"teacher_reviewed": true})
	if e2.data()["validation_status"] != "valid" {
		t.Fatalf("q2: %s", e2.Raw)
	}
	ex = e.postJSON("/api/v1/questions/export", sess, map[string]any{"ids": ids})
	blocked := ex.data()["blocked"].([]any)
	if len(blocked) != 1 || !strings.Contains(blocked[0].(map[string]any)["reason"].(string), "Image Required") {
		t.Fatalf("q2 must wait for its image: %s", ex.Raw)
	}
	if bad := e.put("/api/v1/questions/"+ids[1]+"/image", sess, map[string]any{"image_id": 5, "url": "javascript:alert(1)"}); bad.Status != 400 {
		t.Fatalf("unsafe image url accepted: %d", bad.Status)
	}
	if bad := e.put("/api/v1/questions/"+ids[1]+"/image", sess, map[string]any{"image_id": 0, "url": "https://img.example/x.png"}); bad.Status != 400 {
		t.Fatalf("image id required: %d", bad.Status)
	}
	at := e.put("/api/v1/questions/"+ids[1]+"/image", sess, map[string]any{"image_id": 41, "url": "https://img.example.test/triangle.png", "name": "triangle"})
	if at.Status != 200 || at.data()["teacher_image"].(map[string]any)["id"].(float64) != 41 {
		t.Fatalf("attach: %s", at.Raw)
	}
	ex = e.postJSON("/api/v1/questions/export", sess, map[string]any{"ids": ids})
	ready := ex.data()["questions"].([]any)
	if len(ready) != 3 || len(ex.data()["blocked"].([]any)) != 0 {
		t.Fatalf("all three are ready now: %s", ex.Raw)
	}
	first := ready[1].(map[string]any)
	if first["image"].(map[string]any)["id"].(float64) != 41 || first["correct_option"] != "B" {
		t.Fatalf("export payload: %v", first)
	}

	// 4. duplicate protection: the same paper again adds nothing
	id2 := jobID(t, e.postUpload(sess, map[string]any{"mcq": map[string]any{}}, pdf))
	if e.wait(id2, sess)["status"] != "succeeded" {
		t.Fatal("second job failed")
	}
	m2 := e.get("/api/v1/jobs/"+id2, sess).data()["result"].(map[string]any)["mcq"].(map[string]any)["counts"].(map[string]any)
	if m2["total"].(float64) != 0 || m2["duplicates_skipped"].(float64) != 3 {
		t.Fatalf("duplicates must be skipped: %v", m2)
	}

	// 5. another teacher sees nothing and cannot touch it
	other := e.session("teacher-2")
	if l := e.get("/api/v1/questions", other); l.data()["total"].(float64) != 0 {
		t.Fatal("questions leak between teachers")
	}
	if e.get("/api/v1/questions/"+ids[0], other).Status != 404 || e.patch("/api/v1/questions/"+ids[0], other, map[string]any{"explanation": "hack"}).Status != 404 ||
		e.do("DELETE", "/api/v1/questions/"+ids[0], other, nil, nil).Status != 404 || e.get("/api/v1/question-sets/"+setID, other).Status != 404 {
		t.Fatal("another teacher can reach these questions")
	}
	if e.get("/api/v1/questions", "").Status != 401 {
		t.Fatal("unauthenticated access")
	}

	// 6. search / filter, manual add, delete
	if l := e.get("/api/v1/questions?q=triangle&requires_image=true&has_image=true", sess); l.data()["total"].(float64) != 1 {
		t.Fatalf("filter: %s", l.Raw)
	}
	if l := e.get("/api/v1/questions?status=needs_review", sess); l.data()["total"].(float64) != 0 {
		t.Fatalf("all reviewed: %s", l.Raw)
	}
	man := e.postJSON("/api/v1/questions", sess, map[string]any{"question_text": "What is 5 x 5?", "options": map[string]string{"A": "20", "B": "25", "C": "30", "D": "35"}, "correct_option": "B"})
	if man.Status != 201 || man.data()["origin"] != "manual" || man.data()["validation_status"] != "valid" {
		t.Fatalf("manual add: %s", man.Raw)
	}
	if dup := e.postJSON("/api/v1/questions", sess, map[string]any{"question_text": "What is 5 x 5?", "options": map[string]string{"A": "20", "B": "25", "C": "30", "D": "35"}, "correct_option": "B"}); dup.Status != 409 {
		t.Fatalf("duplicate manual add: %d", dup.Status)
	}
	if e.do("DELETE", "/api/v1/questions/"+ids[0], sess, nil, nil).Status != 200 || e.get("/api/v1/questions/"+ids[0], sess).Status != 404 {
		t.Fatal("delete")
	}
	set := e.get("/api/v1/question-sets/"+setID, sess).data()
	c := set["counts"].(map[string]any)
	if c["total"].(float64) != 2 || len(set["history"].([]any)) < 2 {
		t.Fatalf("set counts after delete / history: %v", set)
	}
	if rn := e.patch("/api/v1/question-sets/"+setID, sess, map[string]any{"name": "Chapter 3 test"}); rn.Status != 200 || rn.data()["name"] != "Chapter 3 test" {
		t.Fatalf("rename: %s", rn.Raw)
	}
	if bd := e.postJSON("/api/v1/questions/bulk-delete", sess, map[string]any{"ids": ids[1:]}); bd.Status != 200 || bd.data()["deleted"].(float64) != 2 {
		t.Fatalf("bulk delete: %s", bd.Raw)
	}
	if ds := e.do("DELETE", "/api/v1/question-sets/"+setID, sess, nil, nil); ds.Status != 200 {
		t.Fatalf("delete set: %s", ds.Raw)
	}
}

// ---------------- scanned input: image -> image-processing -> OCR -> AI -> MCQ ----------------

func TestAutomaticWorkflowImageOCR(t *testing.T) {
	t.Setenv("AI_PROVIDER", "local")
	t.Setenv("AI_FALLBACK_PROVIDERS", "")
	e := realEnv(t, nil)
	if out, err := exec.Command("python3", "-c", "import PIL").CombinedOutput(); err != nil {
		t.Skip("Pillow missing: " + string(out))
	}
	img := filepath.Join(t.TempDir(), "scan.png")
	script := `
import sys
from PIL import Image, ImageDraw, ImageFont
font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34) if __import__("os").path.exists("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf") else ImageFont.load_default(34)
im = Image.new("RGB", (1400, 700), "white")
d = ImageDraw.Draw(im)
lines = ["1. What is the value of 6 + 7 ?", "A) 11", "B) 12", "C) 13", "D) 14", "Ans: C"]
y = 40
for ln in lines:
    d.text((60, y), ln, fill="black", font=font)
    y += 70
im.save(sys.argv[1])
`
	if o, err := exec.Command("python3", "-c", script, img).CombinedOutput(); err != nil {
		t.Skipf("cannot draw the test scan: %v %s", err, o)
	}
	data, _ := os.ReadFile(img)
	sess := e.session("teacher-1")
	id := jobID(t, e.postUpload(sess, map[string]any{"mcq": map[string]any{}}, upload{name: "scan.png", content: data}))
	job := e.wait(id, sess)
	if job["status"] != "succeeded" {
		t.Fatalf("%v", job)
	}
	mcq := e.get("/api/v1/jobs/"+id, sess).data()["result"].(map[string]any)["mcq"].(map[string]any)
	qs := questionsOf(t, e, sess, mcq["set_id"].(string))
	t.Logf("OCR questions: %v", qs)
	if len(qs) != 1 || qs[0]["options"].(map[string]any)["C"] != "13" || qs[0]["correct_option"] != "C" || !strings.Contains(qs[0]["question_text"].(string), "6 + 7") {
		t.Fatalf("the scanned question was not recovered: %v", qs)
	}
	if qs[0]["source"].(map[string]any)["file_name"] != "scan.png" {
		t.Fatalf("source file: %v", qs[0]["source"])
	}
}

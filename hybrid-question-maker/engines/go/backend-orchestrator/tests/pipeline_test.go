package tests

import (
	"strings"
	"testing"
)

func pageText(p map[string]any) string { s, _ := p["text"].(string); return s }

// Pipeline A: normal PDF -> PDF extraction -> structured content (no OCR needed).
func TestPipelineA_NormalPDF(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "normal_pdf"}, upload{name: "paper.pdf", fixture: "text_en.pdf"}))
	job := e.wait(id, keyAlice)
	if job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	c := e.result(id, keyAlice)
	ps := pages(c)
	if len(ps) != 2 || ps[0]["text_source"] != "pdf_text" || !strings.Contains(pageText(ps[0]), "Solve the equation 2x + 3 = 11") || ps[1]["page_number"].(float64) != 2 {
		t.Fatalf("%+v", ps)
	}
	if c["schema_version"].(float64) != 1 || c["stats"].(map[string]any)["pdf_text_pages"].(float64) != 2 {
		t.Fatalf("%+v", c["stats"])
	}
	prog := job["progress"].(map[string]any)
	if prog["percent"].(float64) != 100 || len(prog["steps"].([]any)) == 0 {
		t.Fatalf("%+v", prog)
	}
	if job["result_available"] != true || job["pipeline"] != "normal_pdf" {
		t.Fatalf("%+v", job)
	}
}

// Auto mode decides the order itself: text page -> pdf text, image-only page -> OCR, blank page -> blank.
func TestPipelineAuto_ScannedPagesGoThroughOCR(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postUpload(keyAlice, map[string]any{"languages": "eng"}, upload{name: "mixed.pdf", fixture: "scanned_mixed.pdf"}))
	job := e.wait(id, keyAlice)
	if job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	ps := pages(e.result(id, keyAlice))
	if len(ps) != 3 {
		t.Fatalf("%+v", ps)
	}
	if ps[0]["text_source"] != "pdf_text" || !strings.Contains(pageText(ps[0]), "Digital page") {
		t.Fatalf("page1 %+v", ps[0])
	}
	if ps[1]["text_source"] != "ocr" || !strings.Contains(pageText(ps[1]), "Question 1") || ps[1]["confidence"] == nil || ps[1]["image_ref"] == nil {
		t.Fatalf("page2 %+v", ps[1])
	}
	if ps[2]["text_source"] == "ocr" && pageText(ps[2]) != "" {
		t.Fatalf("blank page produced text: %+v", ps[2])
	}
	// the rendered page image is downloadable through the job's registered outputs
	ref := ps[1]["image_ref"].(string)
	r := e.get("/api/v1/jobs/"+id+"/files/"+ref, keyAlice)
	if r.Status != 200 || r.Header.Get("Content-Type") != "image/png" || len(r.Raw) < 100 || string(r.Raw[1:4]) != "PNG" {
		t.Fatalf("file download: %d %s", r.Status, r.Header.Get("Content-Type"))
	}
	// bob cannot download alice's file
	if e.get("/api/v1/jobs/"+id+"/files/"+ref, keyBob).Status != 404 {
		t.Fatal("foreign file download must be 404")
	}
}

// Pipeline B: scanned PDF path forced for every page: page extraction -> image processing -> OCR.
func TestPipelineB_ForcedOCRAndPageSelection(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "scanned_pdf", "pages": []int{1}, "languages": "eng", "dpi": 200}, upload{name: "p.pdf", fixture: "text_en.pdf"}))
	job := e.wait(id, keyAlice)
	if job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	ps := pages(e.result(id, keyAlice))
	if len(ps) != 1 || ps[0]["text_source"] != "ocr" || !strings.Contains(pageText(ps[0]), "Mathematics Class") {
		t.Fatalf("%+v", ps)
	}
}

// Broken (unmapped glyph) Bengali text layer is detected and OCR'd with the Bengali model.
func TestPipelineAuto_GarbledBengaliTextLayerUsesOCR(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postUpload(keyAlice, nil, upload{name: "bn.pdf", fixture: "text_bn.pdf"}))
	if job := e.wait(id, keyAlice); job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	p := pages(e.result(id, keyAlice))[0]
	if p["text_source"] != "ocr" || !strings.Contains(pageText(p), "গণিত") || !strings.Contains(pageText(p), "সমীকরণটি") {
		t.Fatalf("%+v", p)
	}
	// and the normal_pdf pipeline refuses to pretend: garbled text is flagged for review, not silently trusted
	id = jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "normal_pdf"}, upload{name: "bn.pdf", fixture: "text_bn.pdf"}))
	e.wait(id, keyAlice)
	p = pages(e.result(id, keyAlice))[0]
	if p["needs_review"] != true || !strings.Contains(strings.Join(toStrings(p["review_reasons"]), ","), "garbled_text_layer") {
		t.Fatalf("%+v", p)
	}
}

func toStrings(v any) []string {
	var out []string
	if a, ok := v.([]any); ok {
		for _, x := range a {
			out = append(out, x.(string))
		}
	}
	return out
}

// Pipeline C: image -> image processing -> OCR (+ math + figure crops).
func TestPipelineC_ImageBengaliEnglish(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "image", "languages": "ben+eng"}, upload{name: "scan.png", fixture: "bn_en_line.png"}))
	if job := e.wait(id, keyAlice); job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	p := pages(e.result(id, keyAlice))[0]
	txt := pageText(p)
	if !strings.Contains(txt, "Mathematics Class Test Paper") || !strings.Contains(txt, "প্রশ্ন") || p["lines"] == nil {
		t.Fatalf("%s", txt)
	}
}

func TestPipelineC_MathIsNeverPresentedAsVerified(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "image", "languages": "eng", "math": true}, upload{name: "m.png", fixture: "en_math.png"}))
	if job := e.wait(id, keyAlice); job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	p := pages(e.result(id, keyAlice))[0]
	if p["math"] == nil || p["needs_review"] != true || !strings.Contains(strings.Join(toStrings(p["review_reasons"]), ","), "math_unverified") {
		t.Fatalf("%+v", p)
	}
	for _, m := range p["math"].([]any) {
		mm := m.(map[string]any)
		if mm["needs_review"] != true || mm["latex"] != nil {
			t.Fatalf("math presented as final: %+v", mm)
		}
	}
}

func TestPipelineC_DiagramRegionsAreCropped(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "image", "languages": "eng"}, upload{name: "d.png", fixture: "diagram_page.png"}))
	if job := e.wait(id, keyAlice); job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	p := pages(e.result(id, keyAlice))[0]
	figs, _ := p["figures"].([]any)
	crops := toStrings(p["figure_crops"])
	if len(figs) < 3 || len(crops) != len(figs) {
		t.Fatalf("figures=%d crops=%v", len(figs), crops)
	}
	r := e.get("/api/v1/jobs/"+id+"/files/"+crops[0], keyAlice)
	if r.Status != 200 || r.Header.Get("Content-Type") != "image/png" {
		t.Fatalf("%d", r.Status)
	}
}

// Pipeline D on a file pipeline: structured content -> AI understanding -> configured AI operation -> validated result.
func TestPipelineD_AIOnStructuredContent(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "normal_pdf", "pages": []int{1}, "ai": map[string]any{"operation": "reason_math"}}, upload{name: "p.pdf", fixture: "text_en.pdf"}))
	job := e.wait(id, keyAlice)
	if job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	c := e.result(id, keyAlice)
	ai := c["ai"].(map[string]any)
	res := ai["result"].(map[string]any)
	if ai["validated"] != true || ai["operation"] != "reason_math" || ai["understanding"].(map[string]any)["language"] != "en" {
		t.Fatalf("%+v", ai)
	}
	if !strings.Contains(res["final_answer"].(string), "4") || res["symbolic_check"].(map[string]any)["agrees"] != true {
		t.Fatalf("%+v", res)
	}
}

// Pipeline D standalone: text -> understanding -> verify_answer (a wrong answer is caught by the symbolic check).
func TestPipelineD_StandaloneTextAndChaining(t *testing.T) {
	e := realEnv(t, nil)
	id := jobID(t, e.postJSON("/api/v1/jobs", keyAlice, map[string]any{"pipeline": "ai", "options": map[string]any{
		"text": "Solve 2x + 3 = 11", "ai": map[string]any{"operation": "verify_answer", "params": map[string]any{"answer": "5"}}}}))
	if job := e.wait(id, keyAlice); job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	res := e.result(id, keyAlice)["ai"].(map[string]any)["result"].(map[string]any)
	if res["verdict"] != "incorrect" || res["expected_answer"] != "4" {
		t.Fatalf("%+v", res)
	}
	// chain: reuse the earlier job's structured content
	id2 := jobID(t, e.postJSON("/api/v1/jobs", keyAlice, map[string]any{"pipeline": "ai", "options": map[string]any{
		"content_job_id": id, "ai": map[string]any{"operation": "generate_questions", "params": map[string]any{"count": 3, "language": "en"}}}}))
	if job := e.wait(id2, keyAlice); job["status"] != "succeeded" {
		t.Fatalf("%+v", job)
	}
	qs := e.result(id2, keyAlice)["ai"].(map[string]any)["result"].(map[string]any)["questions"].([]any)
	if len(qs) != 3 {
		t.Fatalf("%+v", qs)
	}
	// someone else's content cannot be used
	if r := e.postJSON("/api/v1/jobs", keyBob, map[string]any{"pipeline": "ai", "options": map[string]any{"content_job_id": id}}); r.Status != 404 {
		t.Fatalf("%d %s", r.Status, r.Raw)
	}
}

// A page that fails must not lose the others; a job whose only input is unreadable fails with a clear code.
func TestPipelineFailureHandling(t *testing.T) {
	e := realEnv(t, nil)
	bad := []byte("%PDF-1.4\nthis is not really a pdf\n")
	id := jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "normal_pdf"}, upload{name: "bad.pdf", content: bad}))
	job := e.wait(id, keyAlice)
	errObj, _ := job["error"].(map[string]any)
	if job["status"] != "failed" || errObj == nil {
		t.Fatalf("%+v", job)
	}
	// the AI step failing (provider not configured) keeps the extracted content and reports the failure
	id = jobID(t, e.postUpload(keyAlice, map[string]any{"pipeline": "normal_pdf", "pages": []int{1}, "ai": map[string]any{"operation": "reason_math", "params": map[string]any{"provider": "openai"}}}, upload{name: "p.pdf", fixture: "text_en.pdf"}))
	job = e.wait(id, keyAlice)
	errObj, _ = job["error"].(map[string]any)
	if job["status"] != "failed" || errObj["code"] != "ai_provider_failed" {
		t.Fatalf("%+v", job)
	}
	c := e.result(id, keyAlice)
	if len(pages(c)) != 1 || c["ai"].(map[string]any)["error"] == nil {
		t.Fatalf("content must survive an AI failure: %+v", c)
	}
	// retry creates a NEW job from the stored upload
	r := e.postJSON("/api/v1/jobs/"+id+"/retry", keyAlice, nil)
	nid := jobID(t, r)
	if nid == id || r.data()["retry_of"] != id {
		t.Fatalf("%+v", r.data())
	}
	if e.wait(nid, keyAlice)["status"] != "failed" { // same provider config => fails again, proving it really re-ran
		t.Fatal("retry did not re-run the pipeline")
	}
	if e.postJSON("/api/v1/jobs/"+id+"/retry", keyBob, nil).Status != 404 {
		t.Fatal("bob must not retry alice's job")
	}
}

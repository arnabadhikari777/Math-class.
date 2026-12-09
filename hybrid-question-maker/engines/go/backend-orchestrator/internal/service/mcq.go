package service

import (
	"context"
	"fmt"
	"sort"
	"strings"
	"time"
	"unicode/utf8"

	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
	"hybridquestionmaker/orchestrator/internal/questions"
)

const (
	engMCQ        = "mcq-engine"
	maxInstrChars = 1500
)

// MCQOptions switches on the fully automatic workflow: extract -> AI -> MCQ validation -> save to the question bank.
// Every field is optional; the teacher never has to write a prompt.
type MCQOptions struct {
	Instructions string `json:"instructions,omitempty"` // optional, applies to this job only
	Subject      string `json:"subject,omitempty"`
	SetName      string `json:"set_name,omitempty"`
}

func parseMCQOptions(raw any) (*MCQOptions, error) {
	if raw == nil {
		return nil, nil
	}
	m, ok := raw.(map[string]any)
	if !ok {
		return nil, fmt.Errorf("mcq must be an object")
	}
	o := &MCQOptions{}
	for k, v := range m {
		s, isStr := v.(string)
		if !isStr {
			if v == nil {
				continue
			}
			return nil, fmt.Errorf("mcq.%s must be text", k)
		}
		s = strings.TrimSpace(s)
		switch k {
		case "instructions":
			if utf8.RuneCountInString(s) > maxInstrChars {
				return nil, fmt.Errorf("mcq.instructions is longer than %d characters", maxInstrChars)
			}
			o.Instructions = s
		case "subject":
			if utf8.RuneCountInString(s) > 80 {
				return nil, fmt.Errorf("mcq.subject is longer than 80 characters")
			}
			o.Subject = s
		case "set_name":
			if utf8.RuneCountInString(s) > 120 {
				return nil, fmt.Errorf("mcq.set_name is longer than 120 characters")
			}
			o.SetName = s
		default:
			return nil, fmt.Errorf("unknown mcq option: %s", k)
		}
	}
	return o, nil
}

// SetQuestionStore attaches the question bank (set before serving; nil disables the automatic MCQ workflow).
func (s *Service) SetQuestionStore(q questions.Store) { s.qs = q }
func (s *Service) Questions() questions.Store         { return s.qs }

func str(v any) string { s, _ := v.(string); return s }

func strPtr(v any) *string {
	if s := strings.TrimSpace(str(v)); s != "" {
		return &s
	}
	return nil
}

func boolOf(v any) bool { b, _ := v.(bool); return b }

// intPtr0 is intPtr that also accepts 0 (chunk indexes start at 0).
func intPtr0(v any) *int {
	if f, ok := v.(float64); ok && f >= 0 && f == float64(int(f)) {
		n := int(f)
		return &n
	}
	return nil
}

func intPtr(v any) *int {
	if f, ok := v.(float64); ok && f >= 1 && f == float64(int(f)) {
		n := int(f)
		return &n
	}
	return nil
}

// ValidateQuestions runs the MCQ engine over raw question objects (also used for teacher edits and manually added questions).
func (s *Service) ValidateQuestions(ctx context.Context, raw []map[string]any) ([]map[string]any, *contract.Error) {
	res := s.mgr.Exec(ctx, contract.NewID("job-"), orchestrator.Spec{Engine: engMCQ, Operation: "validate_mcqs",
		Input: &contract.Input{Params: map[string]any{"questions": raw}}}, orchestrator.Hooks{})
	if res.Cancel {
		return nil, &contract.Error{Code: "cancelled", Message: "cancelled"}
	}
	if res.Err != nil {
		return nil, res.Err
	}
	var out struct {
		Questions []map[string]any `json:"questions"`
	}
	if err := decode(res.Response.Data, &out); err != nil || len(out.Questions) != len(raw) {
		return nil, &contract.Error{Code: "invalid_engine_response", Message: "mcq-engine returned unreadable data"}
	}
	return out.Questions, nil
}

// FromValidated converts one validated record of the MCQ engine into a stored question.
//
// origin: pass one of the four known origins to force it (manual entries, edits that keep the stored one); pass "" to take the origin the
// MCQ engine recorded (extracted | converted | generated). A generic value never overwrites the real one.
func FromValidated(v map[string]any, owner, jobID, setID, origin string, now time.Time) questions.Question {
	if !questions.ValidOrigin(origin) {
		origin = str(v["origin"])
		if !questions.ValidOrigin(origin) {
			origin = questions.OriginExtracted
		}
	}
	q := questions.Question{
		ID: contract.NewID("q-"), SetID: setID, JobID: jobID, Owner: owner, Origin: origin, Version: 1, CreatedAt: now, UpdatedAt: now,
		QuestionText: str(v["question_text"]), Explanation: str(v["explanation"]), Subject: strPtr(v["subject"]), Topic: strPtr(v["topic"]),
		Difficulty: str(v["difficulty"]), Language: str(v["language"]), ContentKey: str(v["content_key"]), ValidationStatus: str(v["validation_status"]),
		Options: map[string]string{"A": "", "B": "", "C": "", "D": ""}, Flags: []string{}, SourceFigureRefs: []questions.FigureRef{}, ValidationIssues: []questions.Issue{},
	}
	if om, ok := v["options"].(map[string]any); ok {
		for k := range q.Options {
			q.Options[k] = str(om[k])
		}
	}
	if ex, ok := v["extra_options"].([]any); ok {
		for _, e := range ex {
			q.ExtraOptions = append(q.ExtraOptions, str(e))
		}
	}
	q.CorrectOption = strPtr(v["correct_option"])
	q.SourceAnswer, q.SourceAnswerFound = strPtr(v["source_answer"]), boolOf(v["source_answer_found"])
	q.AnswerSource, q.AnswerMatchStatus, q.AnswerStatus, q.VerificationMethod = str(v["answer_source"]), str(v["answer_match_status"]), str(v["answer_status"]), str(v["verification_method"])
	if f, ok := v["verification_confidence"].(float64); ok {
		q.VerificationConfidence = &f
	}
	if vi, ok := v["verification_issues"].([]any); ok {
		for _, i := range vi {
			q.VerificationIssues = append(q.VerificationIssues, str(i))
		}
	}
	q.AIProvider, q.AIModel, q.AILevel = strPtr(v["ai_provider"]), strPtr(v["ai_model"]), strPtr(v["ai_level"])
	q.OriginalText, q.SourceSolution, q.ExtractionMethod = strPtr(v["original_text"]), strPtr(v["source_solution"]), strPtr(v["extraction_method"])
	q.MetadataSource, q.TextKey, q.OptionSetKey = str(v["metadata_source"]), str(v["text_key"]), str(v["option_set_key"])
	if f, ok := v["ocr_confidence"].(float64); ok {
		q.OCRConfidence = &f
	}
	q.SourceNumber, q.ChunkIndex = intPtr(v["source_number"]), intPtr0(v["chunk_index"])
	q.RequiresImage, _ = v["requires_image"].(bool)
	q.AnswerVerified, _ = v["answer_verified"].(bool)
	q.Reviewed, _ = v["teacher_reviewed"].(bool)
	if q.RequiresImage {
		n := questions.ImageNote
		q.ImageNote = &n
	}
	if f, ok := v["confidence"].(float64); ok {
		q.Confidence = &f
	}
	if src, ok := v["source"].(map[string]any); ok {
		q.Source = questions.Source{FileName: strPtr(src["file_name"]), PageNumber: intPtr(src["page_number"])}
	}
	if fl, ok := v["flags"].([]any); ok {
		for _, f := range fl {
			q.Flags = append(q.Flags, str(f))
		}
	}
	if is, ok := v["validation_issues"].([]any); ok {
		for _, i := range is {
			im, _ := i.(map[string]any)
			q.ValidationIssues = append(q.ValidationIssues, questions.Issue{Severity: str(im["severity"]), Code: str(im["code"]), Message: str(im["message"])})
		}
	}
	if fr, ok := v["source_figure_refs"].([]any); ok {
		for _, f := range fr {
			fm, _ := f.(map[string]any)
			ref := questions.FigureRef{RefID: str(fm["ref_id"]), FileName: str(fm["file_name"])}
			if p := intPtr(fm["page_number"]); p != nil {
				ref.PageNumber = *p
			}
			q.SourceFigureRefs = append(q.SourceFigureRefs, ref)
		}
	}
	return q
}

// mcqStage: AI extracts MCQ candidates from the structured TEXT (never the images), the MCQ engine validates them,
// the orchestrator saves them. Returns an error only when nothing usable came out of a failed step, or when the document was
// processed only in part (code partial_processing: the questions that were found ARE saved; Retry continues with the rest).
func (r *run) mcqStage(ctx context.Context, contentRel string, c *StructuredContent) *contract.Error {
	if r.s.qs == nil {
		return &contract.Error{Code: "question_store_unavailable", Message: "The question bank is not configured on this server"}
	}
	o := r.opts.MCQ
	params := map[string]any{}
	if o.Instructions != "" {
		params["instructions"] = o.Instructions
	}
	if o.Subject != "" {
		params["subject"] = o.Subject
	}
	if len(r.opts.Pages) > 0 {
		params["page_numbers"] = r.opts.Pages
	}
	// Resume: a retry of a job that stopped part-way continues in the SAME set and sends only the parts that are not done yet.
	var resume *questions.Set
	if r.job.RetryOf != "" {
		rctx, rcancel := context.WithTimeout(context.Background(), 15*time.Second)
		if sets, err := r.s.qs.ListSets(rctx, r.job.Owner, 200); err == nil {
			for i := range sets {
				if sets[i].JobID == r.job.RetryOf && len(sets[i].Chunks) > 0 {
					resume = &sets[i]
					break
				}
			}
		}
		rcancel()
	}
	if resume != nil {
		var todo []int
		for _, ch := range resume.Chunks {
			if ch.Status != "done" && ch.Status != "done_basic" {
				todo = append(todo, ch.Index)
			}
		}
		if len(todo) > 0 {
			params["chunk_indices"] = todo
		} else {
			resume = nil
		}
	}
	ref := contract.Ref{ID: "content", Kind: "file", Path: contentRel, MediaType: "application/json"}
	st := r.addStep(jobs.Step{Name: "ai:extract_mcqs", Engine: engAI, Operation: "extract_mcqs"})
	resp, jerr, cancelled := r.call(st, orchestrator.Spec{Engine: engAI, Operation: "extract_mcqs", Input: &contract.Input{Refs: []contract.Ref{ref}, Params: params}})
	if cancelled {
		return &contract.Error{Code: "cancelled", Message: "cancelled"}
	}
	if jerr != nil {
		c.AI = &AIResult{Operation: "extract_mcqs", Error: &PageError{Step: "extract_mcqs", Code: jerr.Code, Message: jerr.Message}}
		r.mcqSummary = map[string]any{"status": "failed", "error": map[string]any{"code": jerr.Code, "message": jerr.Message, "details": safeDetails(jerr.Details)}}
		return jerrWithStep(jerr, "ai:extract_mcqs")
	}
	var ex struct {
		Questions       []map[string]any `json:"questions"`
		Notes           []string         `json:"notes"`
		ChunksTotal     int              `json:"chunks_total"`
		ChunksDone      int              `json:"chunks_done"`
		Chunks          []map[string]any `json:"chunks"`
		PendingChunks   []int            `json:"pending_chunks"`
		Status          string           `json:"status"`
		Providers       []string         `json:"providers_used"`
		KeySlots        []string         `json:"key_slots_used"`
		Notices         []map[string]any `json:"notices"`
		CapabilityLimit []map[string]any `json:"capability_limits"`
		AnswerKey       map[string]any   `json:"answer_key"`
		APICalls        int              `json:"api_calls"`
		Usage           map[string]any   `json:"usage"`
		EstimatedInput  int              `json:"estimated_input_tokens"`
		AI              map[string]any   `json:"ai"`
	}
	if err := decode(resp.Data, &ex); err != nil {
		return &contract.Error{Code: "invalid_ai_result", Message: "AI engine returned unreadable data", Details: map[string]any{"step": "ai:extract_mcqs"}}
	}
	c.AI = &AIResult{Operation: "extract_mcqs", Validated: true}
	if resp.Metadata != nil {
		for _, w := range resp.Metadata.Warnings {
			r.warn("%s", w)
		}
	}

	var validated []map[string]any
	if len(ex.Questions) > 0 {
		vs := r.addStep(jobs.Step{Name: "validate_mcqs", Engine: engMCQ, Operation: "validate_mcqs"})
		vresp, verr, vc := r.call(vs, orchestrator.Spec{Engine: engMCQ, Operation: "validate_mcqs", Input: &contract.Input{Params: map[string]any{"questions": ex.Questions}}})
		if vc {
			return &contract.Error{Code: "cancelled", Message: "cancelled"}
		}
		if verr != nil {
			return jerrWithStep(verr, "validate_mcqs")
		}
		var vo struct {
			Questions []map[string]any `json:"questions"`
		}
		if err := decode(vresp.Data, &vo); err != nil || len(vo.Questions) != len(ex.Questions) {
			return &contract.Error{Code: "invalid_engine_response", Message: "mcq-engine returned unreadable data", Details: map[string]any{"step": "validate_mcqs"}}
		}
		validated = vo.Questions
	}

	now := time.Now().UTC()
	var files []string
	for _, f := range c.Files {
		files = append(files, f.Name)
	}
	setID := contract.NewID("set-")
	name := o.SetName
	if name == "" {
		name = "Questions " + now.Format("2006-01-02 15:04")
		if len(files) == 1 {
			name = files[0]
		}
	}
	var prevCounts questions.Counts
	if resume != nil {
		setID, name, prevCounts = resume.ID, resume.Name, resume.Counts
	}
	records := chunkRecords(ex.Chunks, resume, r)
	status := "complete"
	for _, rec := range records {
		if rec.Status != "done" && rec.Status != "done_basic" {
			status = "partial"
		}
	}
	if status == "partial" && len(validated) == 0 && resume == nil && ex.ChunksDone == 0 {
		status = "failed"
	}
	ss := r.addStep(jobs.Step{Name: "save_questions", Operation: "save_questions"})
	r.updateStep(ss, func(s *jobs.Step) { s.Status, s.StartedAt = "running", jobs.Now() })
	var qs []questions.Question
	for _, v := range validated {
		qs = append(qs, FromValidated(v, r.job.Owner, r.job.JobID, setID, "", now)) // origin: whatever the engine recorded - never a generic value
	}
	sctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	if resume == nil {
		set := questions.Set{ID: setID, Owner: r.job.Owner, JobID: r.job.JobID, Name: name, SourceFiles: files, Status: status, Chunks: records, CreatedAt: now, UpdatedAt: now,
			History: []questions.Event{{At: jobs.Now(), Type: "job_started", Message: fmt.Sprintf("Processing job %s created from %d file(s)", r.job.JobID, len(files))}}}
		if err := r.s.qs.CreateSet(sctx, set); err != nil {
			r.updateStep(ss, func(s *jobs.Step) {
				s.Status, s.FinishedAt, s.Error = "failed", jobs.Now(), &contract.Error{Code: "question_store_failed", Message: "The questions could not be saved"}
			})
			r.log.Error("create question set failed", "error", err.Error())
			return &contract.Error{Code: "question_store_failed", Message: "The questions could not be saved", Retryable: true, Details: map[string]any{"step": "save_questions"}}
		}
	}
	inserted, dups, err := r.s.qs.InsertQuestions(sctx, qs)
	if err != nil {
		r.log.Error("insert questions failed", "error", err.Error())
		_ = r.s.qs.UpdateSet(sctx, r.job.Owner, setID, nil, nil, strPtrLit("partial"), &questions.Event{At: jobs.Now(), Type: "save_failed", Message: "Saving stopped because of a storage error"})
		r.updateStep(ss, func(s *jobs.Step) {
			s.Status, s.FinishedAt, s.Error = "failed", jobs.Now(), &contract.Error{Code: "question_store_failed", Message: "The questions could not be saved"}
		})
		return &contract.Error{Code: "question_store_failed", Message: "The questions could not be saved", Retryable: true, Details: map[string]any{"step": "save_questions", "saved": inserted}}
	}
	skip := map[string]bool{}
	for _, d := range dups {
		skip[d] = true
	}
	for _, q := range qs {
		if skip[q.ID] && q.ContentKey != "" { // the same question exists already: keep THIS source reference on it instead of losing it
			_ = r.s.qs.AddSeen(sctx, r.job.Owner, q.ContentKey, questions.Seen{FileName: q.Source.FileName, PageNumber: q.Source.PageNumber, JobID: r.job.JobID})
		}
	}
	cnt, _ := questions.Recount(sctx, r.s.qs, r.job.Owner, setID, prevCounts)
	cnt.Duplicates = prevCounts.Duplicates + len(dups)
	cnt.Failed = 0 // describes the CURRENT chunk records (a resumed run that finished everything has none)
	for _, rec := range records {
		if rec.Status == "failed" {
			cnt.Failed++
		}
	}
	_ = r.s.qs.SetChunks(sctx, r.job.Owner, setID, records)
	msg := fmt.Sprintf("%d question(s) saved in this run (%d valid, %d need review, %d invalid, %d need an image)", inserted, cnt.Valid, cnt.NeedsReview, cnt.Invalid, cnt.RequiresImage)
	if len(dups) > 0 {
		msg += fmt.Sprintf("; %d duplicate(s) already in the bank were skipped (their source was recorded on the existing question)", len(dups))
		r.warn("%d question(s) were already in the bank and were not added again", len(dups))
	}
	_ = r.s.qs.UpdateSet(sctx, r.job.Owner, setID, nil, &cnt, &status, &questions.Event{At: jobs.Now(), Type: "questions_saved", Message: msg})
	r.updateStep(ss, func(s *jobs.Step) { s.Status, s.FinishedAt, s.Done = "succeeded", jobs.Now(), 1 })
	if len(ex.Questions) == 0 && status == "complete" {
		r.warn("No questions were found in the uploaded content")
	}
	pendingPages := pagesOfPending(records)
	if status != "complete" {
		r.warn("Only part of the content has been processed (pages still open: %s); use Retry to continue with the rest", pendingPages)
	}
	origins := map[string]int{}
	for _, q := range qs {
		if !skip[q.ID] {
			origins[q.Origin]++
		}
	}
	done := 0
	for _, rec := range records {
		if rec.Status == "done" || rec.Status == "done_basic" {
			done++
		}
	}
	r.mcqSummary = map[string]any{"set_id": setID, "set_name": name, "counts": cnt, "status": status, "providers_used": ex.Providers, "key_slots_used": ex.KeySlots,
		"chunks_total": len(records), "chunks_done": done, "pending_pages": pendingPages, "notices": ex.Notices, "capability_limits": ex.CapabilityLimit, "answer_key": ex.AnswerKey,
		"api_calls": ex.APICalls, "usage": ex.Usage, "estimated_input_tokens": ex.EstimatedInput, "ai": safeAI(ex.AI), "origins": origins, "resumed": resume != nil,
		"saved_this_run": inserted, "failed_chunks": failedChunks(ex.Chunks)}
	if status != "complete" {
		return &contract.Error{Code: "partial_processing", Message: fmt.Sprintf("Only part of the document was processed (%d of %d parts); the questions found so far are saved", done, len(records)),
			Retryable: true, Details: map[string]any{"step": "ai:extract_mcqs", "set_id": setID, "done": done, "total": len(records), "pending_pages": pendingPages}}
	}
	return nil
}

// chunkRecords merges this run's chunk report with the earlier run's: parts this run did not touch keep their old (done) status. If a part
// that was done before now has different text (the upload changed), the teacher is warned instead of trusting the old result silently.
func chunkRecords(report []map[string]any, resume *questions.Set, r *run) []questions.ChunkRecord {
	old := map[int]questions.ChunkRecord{}
	if resume != nil {
		for _, c := range resume.Chunks {
			old[c.Index] = c
		}
	}
	var out []questions.ChunkRecord
	for _, m := range report {
		idx, _ := m["index"].(float64)
		rec := questions.ChunkRecord{Index: int(idx), Status: str(m["status"]), Signature: str(m["signature"]), Reason: str(m["reason"])}
		if pn, ok := m["page_numbers"].([]any); ok {
			for _, p := range pn {
				if f, ok := p.(float64); ok {
					rec.PageNumbers = append(rec.PageNumbers, int(f))
				}
			}
		}
		if fl, ok := m["files"].([]any); ok {
			for _, f := range fl {
				rec.Files = append(rec.Files, str(f))
			}
		}
		if prev, ok := old[rec.Index]; ok && (prev.Status == "done" || prev.Status == "done_basic") {
			if rec.Status == "skipped" {
				rec = prev
			} else if prev.Signature != "" && rec.Signature != "" && prev.Signature != rec.Signature {
				r.warn("The text of part %d changed since it was processed; check its questions", rec.Index+1)
			}
		}
		if rec.Status == "skipped" { // not requested and nothing earlier: treat as still open
			rec.Status = "pending"
		}
		out = append(out, rec)
	}
	return out
}

func pagesOfPending(recs []questions.ChunkRecord) string {
	seen := map[int]bool{}
	var pages []int
	for _, rec := range recs {
		if rec.Status == "done" || rec.Status == "done_basic" {
			continue
		}
		for _, p := range rec.PageNumbers {
			if !seen[p] {
				seen[p] = true
				pages = append(pages, p)
			}
		}
	}
	sort.Ints(pages)
	parts := make([]string, len(pages))
	for i, p := range pages {
		parts[i] = fmt.Sprint(p)
	}
	return strings.Join(parts, ", ")
}

// failedChunks keeps only the non-secret facts about parts that failed (code, message, provider diagnostics) for "Technical details".
func failedChunks(report []map[string]any) []map[string]any {
	var out []map[string]any
	for _, m := range report {
		if str(m["status"]) == "failed" {
			out = append(out, map[string]any{"index": m["index"], "page_numbers": m["page_numbers"], "error": m["error"], "diagnostics": m["diagnostics"]})
		}
	}
	return out
}

// safeAI passes on provider facts that are safe to show: names, status, tokens, finish reason, timing. Nothing else.
func safeAI(ai map[string]any) map[string]any {
	if ai == nil {
		return nil
	}
	out := map[string]any{}
	for _, k := range []string{"provider", "model", "kind", "usage", "elapsed_ms", "fallback_used", "original_provider", "fallback_reason", "attempts", "api_calls", "diagnostics"} {
		if v, ok := ai[k]; ok {
			out[k] = v
		}
	}
	return out
}

func safeDetails(d map[string]any) map[string]any {
	out := map[string]any{}
	for _, k := range []string{"provider_code", "diagnostics", "failures", "api_calls", "failed_chunks", "chunks"} {
		if v, ok := d[k]; ok {
			out[k] = v
		}
	}
	return out
}

func strPtrLit(s string) *string { return &s }

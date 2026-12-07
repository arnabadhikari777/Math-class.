package service

import (
	"context"
	"fmt"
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
func FromValidated(v map[string]any, owner, jobID, setID, origin string, now time.Time) questions.Question {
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
// the orchestrator saves them. Returns an error only when nothing usable came out of a failed step.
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
	ref := contract.Ref{ID: "content", Kind: "file", Path: contentRel, MediaType: "application/json"}
	st := r.addStep(jobs.Step{Name: "ai:extract_mcqs", Engine: engAI, Operation: "extract_mcqs"})
	resp, jerr, cancelled := r.call(st, orchestrator.Spec{Engine: engAI, Operation: "extract_mcqs", Input: &contract.Input{Refs: []contract.Ref{ref}, Params: params}})
	if cancelled {
		return &contract.Error{Code: "cancelled", Message: "cancelled"}
	}
	if jerr != nil {
		c.AI = &AIResult{Operation: "extract_mcqs", Error: &PageError{Step: "extract_mcqs", Code: jerr.Code, Message: jerr.Message}}
		return jerrWithStep(jerr, "ai:extract_mcqs")
	}
	var ex struct {
		Questions    []map[string]any `json:"questions"`
		Notes        []string         `json:"notes"`
		ChunksTotal  int              `json:"chunks_total"`
		ChunksDone   int              `json:"chunks_done"`
		FailedChunks []map[string]any `json:"failed_chunks"`
		Providers    []string         `json:"providers_used"`
		KeySlots     []string         `json:"key_slots_used"`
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
	setID := contract.NewID("set-")
	var files []string
	for _, f := range c.Files {
		files = append(files, f.Name)
	}
	name := o.SetName
	if name == "" {
		name = "Questions " + now.Format("2006-01-02 15:04")
		if len(files) == 1 {
			name = files[0]
		}
	}
	status := "complete"
	if len(ex.FailedChunks) > 0 || ex.ChunksDone < ex.ChunksTotal {
		status = "partial"
	}
	ss := r.addStep(jobs.Step{Name: "save_questions", Operation: "save_questions"})
	r.updateStep(ss, func(s *jobs.Step) { s.Status, s.StartedAt = "running", jobs.Now() })
	cnt := questions.Counts{}
	var qs []questions.Question
	for _, v := range validated {
		q := FromValidated(v, r.job.Owner, r.job.JobID, setID, "generated", now)
		qs = append(qs, q)
	}
	set := questions.Set{ID: setID, Owner: r.job.Owner, JobID: r.job.JobID, Name: name, SourceFiles: files, Status: status, CreatedAt: now, UpdatedAt: now,
		History: []questions.Event{{At: jobs.Now(), Type: "job_started", Message: fmt.Sprintf("Processing job %s created from %d file(s)", r.job.JobID, len(files))}}}
	sctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	if err := r.s.qs.CreateSet(sctx, set); err != nil {
		r.updateStep(ss, func(s *jobs.Step) {
			s.Status, s.FinishedAt, s.Error = "failed", jobs.Now(), &contract.Error{Code: "question_store_failed", Message: "The questions could not be saved"}
		})
		r.log.Error("create question set failed", "error", err.Error())
		return &contract.Error{Code: "question_store_failed", Message: "The questions could not be saved", Retryable: true, Details: map[string]any{"step": "save_questions"}}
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
		if skip[q.ID] {
			continue
		}
		cnt.Total++
		switch q.ValidationStatus {
		case questions.StatusValid:
			cnt.Valid++
		case questions.StatusNeedsReview:
			cnt.NeedsReview++
		default:
			cnt.Invalid++
		}
		if q.RequiresImage {
			cnt.RequiresImage++
		}
	}
	cnt.Duplicates = len(dups)
	msg := fmt.Sprintf("%d question(s) saved (%d valid, %d need review, %d invalid, %d need an image)", cnt.Total, cnt.Valid, cnt.NeedsReview, cnt.Invalid, cnt.RequiresImage)
	if cnt.Duplicates > 0 {
		msg += fmt.Sprintf("; %d duplicate(s) already in the bank were skipped", cnt.Duplicates)
		r.warn("%d question(s) were already in the bank and were not added again", cnt.Duplicates)
	}
	evs := &questions.Event{At: jobs.Now(), Type: "questions_saved", Message: msg}
	_ = r.s.qs.UpdateSet(sctx, r.job.Owner, setID, nil, &cnt, &status, evs)
	r.updateStep(ss, func(s *jobs.Step) { s.Status, s.FinishedAt, s.Done = "succeeded", jobs.Now(), 1 })
	if len(ex.Questions) == 0 {
		r.warn("No questions were found in the uploaded content")
	}
	if status == "partial" {
		r.warn("Only part of the content could be processed by AI; upload again or retry to process the rest")
	}
	r.mcqSummary = map[string]any{"set_id": setID, "set_name": name, "counts": cnt, "status": status, "providers_used": ex.Providers, "key_slots_used": ex.KeySlots,
		"chunks_total": ex.ChunksTotal, "chunks_done": ex.ChunksDone}
	return nil
}

func strPtrLit(s string) *string { return &s }

package questionbank

import (
	"encoding/json"
	"strings"
	"time"

	"hybridquestionmaker/orchestrator/internal/contracts"
)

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

// FromValidated converts one validated record of the MCQ engine into a stored question.
//
// origin: pass one of the four known origins to force it (manual entries, edits that keep the stored one); pass "" to take the origin the
// MCQ engine recorded (extracted | converted | generated). A generic value never overwrites the real one.
func FromValidated(v map[string]any, owner, jobID, setID, origin string, now time.Time) Question {
	if !ValidOrigin(origin) {
		origin = str(v["origin"])
		if !ValidOrigin(origin) {
			origin = OriginExtracted
		}
	}
	q := Question{
		ID: contracts.NewID("q-"), SetID: setID, JobID: jobID, Owner: owner, Origin: origin, Version: 1, CreatedAt: now, UpdatedAt: now,
		QuestionText: str(v["question_text"]), Explanation: str(v["explanation"]), Subject: strPtr(v["subject"]), Topic: strPtr(v["topic"]),
		Difficulty: str(v["difficulty"]), Language: str(v["language"]), ContentKey: str(v["content_key"]), ValidationStatus: str(v["validation_status"]),
		Options: map[string]string{"A": "", "B": "", "C": "", "D": ""}, Flags: []string{}, SourceFigureRefs: []FigureRef{}, ValidationIssues: []Issue{},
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
		n := ImageNote
		q.ImageNote = &n
	}
	if f, ok := v["confidence"].(float64); ok {
		q.Confidence = &f
	}
	if src, ok := v["source"].(map[string]any); ok {
		q.Source = Source{FileName: strPtr(src["file_name"]), PageNumber: intPtr(src["page_number"])}
	}
	if fl, ok := v["flags"].([]any); ok {
		for _, f := range fl {
			q.Flags = append(q.Flags, str(f))
		}
	}
	if is, ok := v["validation_issues"].([]any); ok {
		for _, i := range is {
			im, _ := i.(map[string]any)
			q.ValidationIssues = append(q.ValidationIssues, Issue{Severity: str(im["severity"]), Code: str(im["code"]), Message: str(im["message"])})
		}
	}
	if fr, ok := v["source_figure_refs"].([]any); ok {
		for _, f := range fr {
			fm, _ := f.(map[string]any)
			ref := FigureRef{RefID: str(fm["ref_id"]), FileName: str(fm["file_name"])}
			if p := intPtr(fm["page_number"]); p != nil {
				ref.PageNumber = *p
			}
			q.SourceFigureRefs = append(q.SourceFigureRefs, ref)
		}
	}
	return q
}

// ValidateQuestions validates raw question objects (teacher edits and manually added questions) with the Go validator and
// returns them in the same JSON shape FromValidated reads (numbers as float64 etc.).
//
// The input is first normalised through JSON, exactly as the previous pipeline did when it sent questions to the Python
// engine: handlers pass Go-typed values (map[string]string, structs, ints ...) and the validator only understands plain JSON
// types.
func ValidateQuestions(raw []map[string]any) []map[string]any {
	out := make([]map[string]any, 0, len(raw))
	for i, r := range raw {
		var in any
		if b, err := json.Marshal(r); err == nil {
			_ = json.Unmarshal(b, &in)
		}
		b, _ := json.Marshal(ValidateOne(in, i))
		var m map[string]any
		_ = json.Unmarshal(b, &m)
		out = append(out, m)
	}
	return out
}

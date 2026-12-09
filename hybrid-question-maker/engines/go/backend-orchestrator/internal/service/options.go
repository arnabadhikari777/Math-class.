package service

import (
	"encoding/json"
	"fmt"
	"regexp"
	"sort"
	"strings"
)

const (
	PipelineAuto       = "auto"
	PipelineNormalPDF  = "normal_pdf"  // Pipeline A
	PipelineScannedPDF = "scanned_pdf" // Pipeline B
	PipelineImage      = "image"       // Pipeline C
	PipelineAI         = "ai"          // Pipeline D (standalone, on existing structured content / text)
)

var langRe = regexp.MustCompile(`^[a-z]{3}(_[a-z]+)?(\+[a-z]{3}(_[a-z]+)?){0,3}$`)

// AIOptions configures Pipeline D. understand_question always runs first; Operation (if different) runs second.
type AIOptions struct {
	Operation string         `json:"operation"`
	Params    map[string]any `json:"params,omitempty"`
}

type Options struct {
	Pipeline      string      `json:"pipeline"`
	Pages         []int       `json:"pages,omitempty"`
	Languages     string      `json:"languages"`
	DPI           int         `json:"dpi"`
	Math          bool        `json:"math"`
	AutoOrient    bool        `json:"auto_orient"`
	MinConfidence float64     `json:"min_confidence"`
	OCR           bool        `json:"ocr"`
	AI            *AIOptions  `json:"ai,omitempty"`
	MCQ           *MCQOptions `json:"mcq,omitempty"` // automatic question extraction + validation + saving
	Text          string      `json:"-"`             // standalone AI pipeline: inline text
	ContentJobID  string      `json:"content_job_id,omitempty"`
}

var aiOps = map[string]bool{"understand_question": true, "generate_questions": true, "reason_math": true, "verify_answer": true}

// ParseOptions validates the user-supplied options object (strict: unknown keys are rejected).
func ParseOptions(raw map[string]any, hasFiles bool) (Options, error) {
	o := Options{Pipeline: PipelineAuto, Languages: "ben+eng", DPI: 250, MinConfidence: 70, OCR: true}
	allowed := map[string]bool{"pipeline": true, "pages": true, "languages": true, "dpi": true, "math": true, "auto_orient": true, "min_confidence": true, "ocr": true, "ai": true, "mcq": true, "text": true, "content_job_id": true}
	var unknown []string
	for k := range raw {
		if !allowed[k] {
			unknown = append(unknown, k)
		}
	}
	if len(unknown) > 0 {
		sort.Strings(unknown)
		return o, fmt.Errorf("unknown option(s): %s", strings.Join(unknown, ", "))
	}
	b, _ := json.Marshal(raw)
	var typed struct {
		Pipeline      *string    `json:"pipeline"`
		Pages         []float64  `json:"pages"`
		Languages     *string    `json:"languages"`
		DPI           *float64   `json:"dpi"`
		Math          *bool      `json:"math"`
		AutoOrient    *bool      `json:"auto_orient"`
		MinConfidence *float64   `json:"min_confidence"`
		OCR           *bool      `json:"ocr"`
		AI            *AIOptions `json:"ai"`
		Text          *string    `json:"text"`
		ContentJobID  *string    `json:"content_job_id"`
	}
	if err := json.Unmarshal(b, &typed); err != nil {
		return o, fmt.Errorf("options have the wrong type: %v", err)
	}
	if typed.Pipeline != nil {
		o.Pipeline = *typed.Pipeline
	}
	switch o.Pipeline {
	case PipelineAuto, PipelineNormalPDF, PipelineScannedPDF, PipelineImage, PipelineAI:
	default:
		return o, fmt.Errorf("pipeline must be one of auto, normal_pdf, scanned_pdf, image, ai")
	}
	if o.Pipeline == PipelineAI && hasFiles {
		return o, fmt.Errorf("pipeline ai works on text or an earlier job, not on uploaded files (use the ai option with a file pipeline instead)")
	}
	if o.Pipeline != PipelineAI && !hasFiles {
		return o, fmt.Errorf("this pipeline needs at least one uploaded file")
	}
	if len(typed.Pages) > 0 {
		if len(typed.Pages) > 2000 {
			return o, fmt.Errorf("too many pages selected")
		}
		seen := map[int]bool{}
		for _, f := range typed.Pages {
			n := int(f)
			if float64(n) != f || n < 1 || n > 100000 {
				return o, fmt.Errorf("pages must be positive whole numbers")
			}
			if !seen[n] {
				seen[n] = true
				o.Pages = append(o.Pages, n)
			}
		}
		sort.Ints(o.Pages)
	}
	if typed.Languages != nil {
		o.Languages = *typed.Languages
		if !langRe.MatchString(o.Languages) {
			return o, fmt.Errorf("languages must look like ben+eng")
		}
	}
	if typed.DPI != nil {
		if *typed.DPI < 72 || *typed.DPI > 400 || *typed.DPI != float64(int(*typed.DPI)) {
			return o, fmt.Errorf("dpi must be a whole number between 72 and 400")
		}
		o.DPI = int(*typed.DPI)
	}
	if typed.MinConfidence != nil {
		if *typed.MinConfidence < 0 || *typed.MinConfidence > 100 {
			return o, fmt.Errorf("min_confidence must be between 0 and 100")
		}
		o.MinConfidence = *typed.MinConfidence
	}
	if typed.Math != nil {
		o.Math = *typed.Math
	}
	if typed.AutoOrient != nil {
		o.AutoOrient = *typed.AutoOrient
	} else {
		o.AutoOrient = o.Pipeline == PipelineImage
	}
	if typed.OCR != nil {
		o.OCR = *typed.OCR
	}
	if o.Pipeline == PipelineNormalPDF {
		o.OCR = false
	}
	if typed.AI != nil {
		if !aiOps[typed.AI.Operation] {
			return o, fmt.Errorf("ai.operation must be one of understand_question, generate_questions, reason_math, verify_answer")
		}
		if typed.AI.Operation == "verify_answer" {
			if a, _ := typed.AI.Params["answer"].(string); strings.TrimSpace(a) == "" {
				return o, fmt.Errorf("ai.params.answer is required for verify_answer")
			}
		}
		if _, bad := typed.AI.Params["text"]; bad {
			return o, fmt.Errorf("ai.params.text is not allowed: the extracted content is passed automatically")
		}
		o.AI = typed.AI
	}
	if mraw, present := raw["mcq"]; present {
		m, err := parseMCQOptions(mraw)
		if err != nil {
			return o, err
		}
		if m != nil && o.AI != nil {
			return o, fmt.Errorf("mcq and ai cannot be combined: mcq already runs the AI step itself")
		}
		if m != nil && o.Pipeline == PipelineAI {
			return o, fmt.Errorf("mcq works on uploaded files, not on the standalone ai pipeline")
		}
		o.MCQ = m
	}
	if o.Pipeline == PipelineAI {
		if o.AI == nil {
			o.AI = &AIOptions{Operation: "understand_question"}
		}
		if typed.Text != nil {
			o.Text = *typed.Text
		}
		if typed.ContentJobID != nil {
			o.ContentJobID = *typed.ContentJobID
		}
		if (o.Text == "") == (o.ContentJobID == "") {
			return o, fmt.Errorf("pipeline ai needs exactly one of text or content_job_id")
		}
		if len(o.Text) > 20000 {
			return o, fmt.Errorf("text is longer than 20000 characters")
		}
	}
	return o, nil
}

// Map returns the options as stored on the job record (secrets never belong here; inline text is omitted).
func (o Options) Map() map[string]any {
	b, _ := json.Marshal(o)
	var m map[string]any
	_ = json.Unmarshal(b, &m)
	return m
}

// NormalizeStoredOptions rebuilds a clean options map from a job record so ParseOptions can
// re-accept it after MongoDB round-trips (int/float drift) and after older versions stored
// extra zero-value keys. Only known keys are kept; numbers are normalized to float64.
func NormalizeStoredOptions(raw map[string]any) map[string]any {
	if raw == nil {
		return map[string]any{}
	}
	allowed := map[string]bool{"pipeline": true, "pages": true, "languages": true, "dpi": true, "math": true, "auto_orient": true, "min_confidence": true, "ocr": true, "ai": true, "mcq": true, "content_job_id": true}
	out := map[string]any{}
	for k, v := range raw {
		if !allowed[k] {
			continue
		}
		switch k {
		case "pages":
			if arr, ok := v.([]any); ok {
				pages := make([]any, 0, len(arr))
				for _, p := range arr {
					switch n := p.(type) {
					case float64:
						pages = append(pages, n)
					case int:
						pages = append(pages, float64(n))
					case int32:
						pages = append(pages, float64(n))
					case int64:
						pages = append(pages, float64(n))
					}
				}
				if len(pages) > 0 {
					out[k] = pages
				}
			}
		case "dpi", "min_confidence":
			switch n := v.(type) {
			case float64:
				out[k] = n
			case int:
				out[k] = float64(n)
			case int32:
				out[k] = float64(n)
			case int64:
				out[k] = float64(n)
			}
		case "math", "auto_orient", "ocr":
			if b, ok := v.(bool); ok {
				out[k] = b
			}
		case "pipeline", "languages", "content_job_id":
			if s, ok := v.(string); ok && s != "" {
				out[k] = s
			}
		case "ai":
			if m, ok := v.(map[string]any); ok && len(m) > 0 {
				out[k] = m
			}
		case "mcq":
			// An EMPTY mcq object is meaningful: it is what every automatic upload sends and it switches the question stage ON.
			// Dropping it made a retried job silently skip the question stage and produce no questions.
			if m, ok := v.(map[string]any); ok {
				out[k] = m
			}
		default:
			out[k] = v
		}
	}
	return out
}

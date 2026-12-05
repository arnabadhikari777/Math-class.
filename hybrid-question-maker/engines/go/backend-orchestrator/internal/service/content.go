package service

import (
	"encoding/json"
	"os"
	"path/filepath"
)

// StructuredContent is the output of pipelines A-C and the input of pipeline D
// (shared/contracts/structured-content.schema.json).
type StructuredContent struct {
	SchemaVersion int            `json:"schema_version"`
	JobID         string         `json:"job_id"`
	SourceJobID   string         `json:"source_job_id,omitempty"` // set when a pipeline-D job reuses another job's content
	Pipeline      string         `json:"pipeline"`
	Files         []ContentFile  `json:"files"`
	Pages         []ContentPage  `json:"pages"`
	Warnings      []string       `json:"warnings"`
	Stats         map[string]int `json:"stats"`
	AI            *AIResult      `json:"ai,omitempty"`
}

type ContentFile struct {
	Index     int    `json:"index"`
	Name      string `json:"name"`
	Kind      string `json:"kind"`
	PageCount int    `json:"page_count"`
}

type PageError struct {
	Step    string `json:"step"`
	Code    string `json:"code"`
	Message string `json:"message"`
}

type ContentPage struct {
	FileIndex      int             `json:"file_index"`
	FileName       string          `json:"file_name"`
	PageNumber     int             `json:"page_number"`
	Text           string          `json:"text"`
	TextSource     string          `json:"text_source"` // pdf_text | ocr | none
	Classification string          `json:"classification,omitempty"`
	Confidence     *float64        `json:"confidence,omitempty"` // OCR mean confidence 0-100
	NeedsReview    bool            `json:"needs_review"`
	ReviewReasons  []string        `json:"review_reasons,omitempty"`
	UncertainWords int             `json:"uncertain_words,omitempty"`
	Language       string          `json:"language,omitempty"`
	ImageRef       string          `json:"image_ref,omitempty"`
	Lines          json.RawMessage `json:"lines,omitempty"`
	Math           json.RawMessage `json:"math,omitempty"`
	Figures        json.RawMessage `json:"figures,omitempty"`
	FigureCrops    []string        `json:"figure_crops,omitempty"`
	Error          *PageError      `json:"error,omitempty"`
}

type AIResult struct {
	Understanding json.RawMessage `json:"understanding,omitempty"`
	Operation     string          `json:"operation,omitempty"`
	Result        json.RawMessage `json:"result,omitempty"`
	Error         *PageError      `json:"error,omitempty"`
	Validated     bool            `json:"validated"`
}

// writeJSONAtomic writes v to path via a temp file + rename (readers never see a half-written file).
func writeJSONAtomic(path string, v any) (int64, error) {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return 0, err
	}
	b, err := json.Marshal(v)
	if err != nil {
		return 0, err
	}
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, b, 0o600); err != nil {
		return 0, err
	}
	if err := os.Rename(tmp, path); err != nil {
		_ = os.Remove(tmp)
		return 0, err
	}
	return int64(len(b)), nil
}

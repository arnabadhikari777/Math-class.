// Package questions holds the persistent question bank of Hybrid Question Maker (collections hqm_question_sets and
// hqm_questions). Only the Go orchestrator touches it; engines never see the database.
package questionbank

import (
	"context"
	"encoding/json"
	"errors"
	"time"
)

const (
	CollectionSets      = "hqm_question_sets"
	CollectionQuestions = "hqm_questions"

	StatusValid       = "valid"
	StatusNeedsReview = "needs_review"
	StatusInvalid     = "invalid"

	ImageNote = "Image Required"

	// where a question came from (never overwritten by a generic value)
	OriginExtracted = "extracted" // copied from the source with its own options
	OriginConverted = "converted" // the source had no options: the AI wrote them
	OriginGenerated = "generated" // the AI wrote the question from teaching text
	OriginManual    = "manual"    // typed by the teacher

	// per-question processing status (derived, see ProcessingStatus)
	ProcReady           = "ready"
	ProcNeedsReview     = "needs_review"
	ProcInvalid         = "invalid"
	ProcWaitingForImage = "waiting_for_image"
)

// ValidOrigin reports whether o is one of the four known origins.
func ValidOrigin(o string) bool {
	return o == OriginExtracted || o == OriginConverted || o == OriginGenerated || o == OriginManual
}

var (
	ErrNotFound  = errors.New("not found")
	ErrConflict  = errors.New("the question was changed by someone else; reload and try again")
	ErrDuplicate = errors.New("an identical question already exists in the bank")
)

type Issue struct {
	Severity string `json:"severity" bson:"severity"`
	Code     string `json:"code" bson:"code"`
	Message  string `json:"message" bson:"message"`
}

// ImageRef points at an image the teacher attached through Math Class's existing image library (the picture itself
// is never stored here and is never sent to an AI provider).
type ImageRef struct {
	ID         int    `json:"id" bson:"id"`   // Math Class bank_images.id
	URL        string `json:"url" bson:"url"` // https URL served by Math Class
	Name       string `json:"name,omitempty" bson:"name,omitempty"`
	AttachedAt string `json:"attached_at" bson:"attached_at"`
}

// FigureRef is a figure the pipeline FOUND in the source file: kept for the teacher to look at, never auto-attached.
type FigureRef struct {
	RefID      string `json:"ref_id" bson:"ref_id"`
	FileName   string `json:"file_name,omitempty" bson:"file_name,omitempty"`
	PageNumber int    `json:"page_number,omitempty" bson:"page_number,omitempty"`
}

type Source struct {
	FileName   *string `json:"file_name" bson:"file_name"`
	PageNumber *int    `json:"page_number" bson:"page_number"`
}

// Seen records another place the SAME question was found (another PDF, page or job). The duplicate is not stored twice, but its
// source reference is kept on the question that already exists.
type Seen struct {
	FileName   *string `json:"file_name" bson:"file_name"`
	PageNumber *int    `json:"page_number" bson:"page_number"`
	JobID      string  `json:"job_id" bson:"job_id"`
}

type Question struct {
	ID               string            `json:"id" bson:"_id"`
	SetID            string            `json:"set_id" bson:"set_id"`
	JobID            string            `json:"job_id" bson:"job_id"`
	Owner            string            `json:"-" bson:"owner"`
	QuestionText     string            `json:"question_text" bson:"question_text"`
	Options          map[string]string `json:"options" bson:"options"` // A..D
	ExtraOptions     []string          `json:"extra_options,omitempty" bson:"extra_options,omitempty"`
	CorrectOption    *string           `json:"correct_option" bson:"correct_option"`
	Explanation      string            `json:"explanation" bson:"explanation"`
	Subject          *string           `json:"subject" bson:"subject"`
	Topic            *string           `json:"topic" bson:"topic"`
	Difficulty       string            `json:"difficulty" bson:"difficulty"`
	Language         string            `json:"language" bson:"language"`
	RequiresImage    bool              `json:"requires_image" bson:"requires_image"`
	ImageNote        *string           `json:"image_requirement_note" bson:"image_requirement_note"`
	TeacherImage     *ImageRef         `json:"teacher_image" bson:"teacher_image"`
	SourceFigureRefs []FigureRef       `json:"source_figure_refs" bson:"source_figure_refs"`
	Source           Source            `json:"source" bson:"source"`
	Confidence       *float64          `json:"confidence" bson:"confidence"`
	Flags            []string          `json:"flags" bson:"flags"`
	AnswerVerified   bool              `json:"answer_verified" bson:"answer_verified"` // INDEPENDENT verification only
	// answer record: where the answer came from, whether it matched an option, whether anything independent agrees (all optional for old records)
	SourceAnswer           *string  `json:"source_answer" bson:"source_answer,omitempty"`
	SourceAnswerFound      bool     `json:"source_answer_found" bson:"source_answer_found"`
	AnswerSource           string   `json:"answer_source" bson:"answer_source,omitempty"`             // source_inline | source_key | ai | teacher | none | unknown ("" = stored before this field existed)
	AnswerMatchStatus      string   `json:"answer_match_status" bson:"answer_match_status,omitempty"` // matched | not_matched | mismatch | none
	AnswerStatus           string   `json:"answer_status" bson:"answer_status,omitempty"`             // the one status the teacher sees (derived by the MCQ engine)
	VerificationMethod     string   `json:"verification_method" bson:"verification_method,omitempty"`
	VerificationConfidence *float64 `json:"verification_confidence" bson:"verification_confidence,omitempty"`
	VerificationIssues     []string `json:"verification_issues" bson:"verification_issues,omitempty"`
	// provenance
	AIProvider       *string   `json:"ai_provider" bson:"ai_provider,omitempty"`
	AIModel          *string   `json:"ai_model" bson:"ai_model,omitempty"`
	AILevel          *string   `json:"ai_level" bson:"ai_level,omitempty"` // llm | basic (rule-based reading is never presented as AI)
	OriginalText     *string   `json:"original_text" bson:"original_text,omitempty"`
	SourceSolution   *string   `json:"source_solution" bson:"source_solution,omitempty"`
	ExtractionMethod *string   `json:"extraction_method" bson:"extraction_method,omitempty"`
	OCRConfidence    *float64  `json:"ocr_confidence" bson:"ocr_confidence,omitempty"`
	SourceNumber     *int      `json:"source_number" bson:"source_number,omitempty"`
	ChunkIndex       *int      `json:"chunk_index" bson:"chunk_index,omitempty"`
	MetadataSource   string    `json:"metadata_source" bson:"metadata_source,omitempty"` // ai | teacher | teacher_hint | unknown : a teacher value is never replaced by AI
	TextKey          string    `json:"-" bson:"text_key,omitempty"`
	OptionSetKey     string    `json:"-" bson:"option_set_key,omitempty"`
	AlsoFoundIn      []Seen    `json:"also_found_in" bson:"also_found_in,omitempty"`
	ValidationStatus string    `json:"validation_status" bson:"validation_status"`
	ValidationIssues []Issue   `json:"validation_issues" bson:"validation_issues"`
	ContentKey       string    `json:"-" bson:"content_key"`
	Origin           string    `json:"origin" bson:"origin"`                     // generated | manual
	Reviewed         bool      `json:"teacher_reviewed" bson:"teacher_reviewed"` // the teacher approved the doubtful parts
	Saved            bool      `json:"saved" bson:"saved"`                       // "keep for later"
	TeacherEdited    bool      `json:"teacher_edited" bson:"teacher_edited"`
	Version          int       `json:"version" bson:"version"`
	CreatedAt        time.Time `json:"created_at" bson:"created_at"`
	UpdatedAt        time.Time `json:"updated_at" bson:"updated_at"`
}

// ProcessingStatus is the one per-question state the teacher sees. It is DERIVED from the stored facts, never set by a UI flag:
// a question with a missing image is never "ready", and neither is one with a missing or contradicted answer.
func (q Question) ProcessingStatus() string {
	switch {
	case q.ValidationStatus == StatusInvalid:
		return ProcInvalid
	case q.RequiresImage && q.TeacherImage == nil:
		return ProcWaitingForImage
	}
	if ok, _ := q.Importable(); ok {
		return ProcReady
	}
	return ProcNeedsReview
}

// MarshalJSON adds the derived fields (processing_status, importable, import_blocker) to every API response.
func (q Question) MarshalJSON() ([]byte, error) {
	type plain Question
	ok, why := q.Importable()
	return json.Marshal(struct {
		plain
		ProcessingStatus string `json:"processing_status"`
		Importable       bool   `json:"importable"`
		ImportBlocker    string `json:"import_blocker,omitempty"`
	}{plain(q), q.ProcessingStatus(), ok, why})
}

// Importable reports whether the question can be added to a Math Class test right now.
func (q Question) Importable() (bool, string) {
	switch {
	case q.ValidationStatus == StatusInvalid:
		return false, "The question has errors that must be fixed first"
	case q.ValidationStatus != StatusValid:
		return false, "Review the question and approve it first"
	case q.CorrectOption == nil:
		return false, "Choose the correct answer first"
	case q.RequiresImage && q.TeacherImage == nil:
		return false, "Image Required: upload the image first"
	}
	return true, ""
}

type Event struct {
	At      string `json:"at" bson:"at"`
	Type    string `json:"type" bson:"type"`
	Message string `json:"message" bson:"message"`
}

type Counts struct {
	Total         int `json:"total" bson:"total"`
	Valid         int `json:"valid" bson:"valid"`
	NeedsReview   int `json:"needs_review" bson:"needs_review"`
	Invalid       int `json:"invalid" bson:"invalid"`
	RequiresImage int `json:"requires_image" bson:"requires_image"`
	Duplicates    int `json:"duplicates_skipped" bson:"duplicates_skipped"`
	Ready         int `json:"ready" bson:"ready"`   // usable in an exam right now (see Question.ProcessingStatus)
	Failed        int `json:"failed" bson:"failed"` // source parts the AI could not process (questions that were never created)
}

// Recount rebuilds the counters of a set from the stored questions (the single definition used by saving, editing and resuming).
func Recount(ctx context.Context, st Store, owner, setID string, prev Counts) (Counts, error) {
	qs, _, err := st.ListQuestions(ctx, owner, Filter{SetID: setID, Limit: 5000})
	if err != nil {
		return prev, err
	}
	c := Counts{Duplicates: prev.Duplicates, Failed: prev.Failed}
	for _, q := range qs {
		c.Total++
		switch q.ValidationStatus {
		case StatusValid:
			c.Valid++
		case StatusNeedsReview:
			c.NeedsReview++
		default:
			c.Invalid++
		}
		if q.RequiresImage && q.TeacherImage == nil {
			c.RequiresImage++
		}
		if q.ProcessingStatus() == ProcReady {
			c.Ready++
		}
	}
	return c, nil
}

type Set struct {
	ID          string        `json:"id" bson:"_id"`
	Owner       string        `json:"-" bson:"owner"`
	JobID       string        `json:"job_id" bson:"job_id"`
	Name        string        `json:"name" bson:"name"`
	SourceFiles []string      `json:"source_files" bson:"source_files"`
	Counts      Counts        `json:"counts" bson:"counts"`
	Status      string        `json:"status" bson:"status"`                     // complete | partial | failed
	Chunks      []ChunkRecord `json:"chunks,omitempty" bson:"chunks,omitempty"` // which parts of the source are done / failed / pending (resume)
	History     []Event       `json:"history" bson:"history"`
	CreatedAt   time.Time     `json:"created_at" bson:"created_at"`
	UpdatedAt   time.Time     `json:"updated_at" bson:"updated_at"`
}

// ChunkRecord traces one AI work unit back to the original pages so a later run can continue where this one stopped.
type ChunkRecord struct {
	Index       int      `json:"index" bson:"index"`
	Status      string   `json:"status" bson:"status"` // done | done_basic | failed | pending
	PageNumbers []int    `json:"page_numbers" bson:"page_numbers"`
	Files       []string `json:"files,omitempty" bson:"files,omitempty"`
	Signature   string   `json:"signature,omitempty" bson:"signature,omitempty"`
	Reason      string   `json:"reason,omitempty" bson:"reason,omitempty"`
}

type Filter struct {
	SetID, JobID, Status, Subject, Topic, Difficulty, Language, Q string
	RequiresImage, HasImage, Saved                                *bool
	Limit, Skip                                                   int
}

// Patch is a teacher edit: nil fields stay as they are. Content fields trigger re-validation by the MCQ engine.
type Patch struct {
	QuestionText  *string            `json:"question_text"`
	Options       *map[string]string `json:"options"`
	CorrectOption *string            `json:"correct_option"` // "" clears the answer
	Explanation   *string            `json:"explanation"`
	Subject       *string            `json:"subject"`
	Topic         *string            `json:"topic"`
	Difficulty    *string            `json:"difficulty"`
	RequiresImage *bool              `json:"requires_image"`
	Saved         *bool              `json:"saved"`
	Reviewed      *bool              `json:"teacher_reviewed"` // "approve": accept doubtful OCR/AI parts (errors and a missing answer are never waived)
}

type Store interface {
	CreateSet(ctx context.Context, s Set) error
	GetSet(ctx context.Context, owner, id string) (Set, error)
	ListSets(ctx context.Context, owner string, limit int) ([]Set, error)
	UpdateSet(ctx context.Context, owner, id string, name *string, counts *Counts, status *string, ev *Event) error
	DeleteSet(ctx context.Context, owner, id string) (int, error)
	// SetChunks stores which parts of the source are done / failed / pending, so a later run continues where this one stopped.
	SetChunks(ctx context.Context, owner, id string, chunks []ChunkRecord) error

	// InsertQuestions stores new questions and silently skips any whose content already exists for this owner
	// (duplicate protection, enforced by a unique index). Returns the ids skipped as duplicates.
	InsertQuestions(ctx context.Context, qs []Question) (inserted int, duplicates []string, err error)
	// AddSeen records where a skipped duplicate was found on the question that already exists (idempotent per file/page/job).
	AddSeen(ctx context.Context, owner, contentKey string, s Seen) error
	GetQuestion(ctx context.Context, owner, id string) (Question, error)
	GetQuestions(ctx context.Context, owner string, ids []string) ([]Question, error)
	ListQuestions(ctx context.Context, owner string, f Filter) ([]Question, int, error)
	// ReplaceQuestion writes a full edited question if its stored version still equals q.Version-1 (optimistic lock).
	ReplaceQuestion(ctx context.Context, q Question) error
	DeleteQuestions(ctx context.Context, owner string, ids []string) (int, error)
	Ping(ctx context.Context) error
}

func nowUTC() time.Time { return time.Now().UTC() }

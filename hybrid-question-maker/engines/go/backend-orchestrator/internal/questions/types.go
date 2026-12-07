// Package questions holds the persistent question bank of Hybrid Question Maker (collections hqm_question_sets and
// hqm_questions). Only the Go orchestrator touches it; engines never see the database.
package questions

import (
	"context"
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
)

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
	AnswerVerified   bool              `json:"answer_verified" bson:"answer_verified"`
	ValidationStatus string            `json:"validation_status" bson:"validation_status"`
	ValidationIssues []Issue           `json:"validation_issues" bson:"validation_issues"`
	ContentKey       string            `json:"-" bson:"content_key"`
	Origin           string            `json:"origin" bson:"origin"`                     // generated | manual
	Reviewed         bool              `json:"teacher_reviewed" bson:"teacher_reviewed"` // the teacher approved the doubtful parts
	Saved            bool              `json:"saved" bson:"saved"`                       // "keep for later"
	TeacherEdited    bool              `json:"teacher_edited" bson:"teacher_edited"`
	Version          int               `json:"version" bson:"version"`
	CreatedAt        time.Time         `json:"created_at" bson:"created_at"`
	UpdatedAt        time.Time         `json:"updated_at" bson:"updated_at"`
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
}

type Set struct {
	ID          string    `json:"id" bson:"_id"`
	Owner       string    `json:"-" bson:"owner"`
	JobID       string    `json:"job_id" bson:"job_id"`
	Name        string    `json:"name" bson:"name"`
	SourceFiles []string  `json:"source_files" bson:"source_files"`
	Counts      Counts    `json:"counts" bson:"counts"`
	Status      string    `json:"status" bson:"status"` // complete | partial
	History     []Event   `json:"history" bson:"history"`
	CreatedAt   time.Time `json:"created_at" bson:"created_at"`
	UpdatedAt   time.Time `json:"updated_at" bson:"updated_at"`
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

	// InsertQuestions stores new questions and silently skips any whose content already exists for this owner
	// (duplicate protection, enforced by a unique index). Returns the ids skipped as duplicates.
	InsertQuestions(ctx context.Context, qs []Question) (inserted int, duplicates []string, err error)
	GetQuestion(ctx context.Context, owner, id string) (Question, error)
	GetQuestions(ctx context.Context, owner string, ids []string) ([]Question, error)
	ListQuestions(ctx context.Context, owner string, f Filter) ([]Question, int, error)
	// ReplaceQuestion writes a full edited question if its stored version still equals q.Version-1 (optimistic lock).
	ReplaceQuestion(ctx context.Context, q Question) error
	DeleteQuestions(ctx context.Context, owner string, ids []string) (int, error)
	Ping(ctx context.Context) error
}

func nowUTC() time.Time { return time.Now().UTC() }

// Package genbank is the Phase 2 store for generated questions, question sets, generation jobs and test attempts.
//
// Collections (all HQM-owned, prefix hqm_; the legacy hqm_questions / hqm_question_sets collections of Phase 1.1, which the
// Math Class "Hybrid Question Bank" page still reads, are NOT touched):
//
//	hqm_gen_questions   one document per generated MCQ (stable category ids, never category names)
//	hqm_gen_sets        question sets
//	hqm_gen_jobs        generation jobs (progress, partial-failure report)
//	hqm_test_attempts   test attempts (answers + score)
package genbank

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strings"
	"time"
	"unicode"

	"golang.org/x/text/unicode/norm"
)

const (
	CollQuestions = "hqm_gen_questions"
	CollSets      = "hqm_gen_sets"
	CollJobs      = "hqm_gen_jobs"
	CollAttempts  = "hqm_test_attempts"

	TypeMCQ = "MCQ" // the only question type
)

// Verification statuses (the final status Go assigns after collecting both engines).
const (
	Verified          = "VERIFIED"
	NeedsReview       = "NEEDS_REVIEW"
	Unverified        = "UNVERIFIED"
	VerificationError = "VERIFICATION_ERROR"
)

// Teacher review statuses.
const (
	ReviewPending  = "pending"
	ReviewApproved = "approved"
	ReviewRejected = "rejected"
)

// Set statuses.
const (
	SetGenerating = "generating"
	SetComplete   = "complete"
	SetPartial    = "partial"
	SetFailed     = "failed"
)

// Job statuses.
const (
	JobQueued    = "queued"
	JobRunning   = "running"
	JobCompleted = "completed"
	JobPartial   = "partial"
	JobFailed    = "failed"
	JobCancelled = "cancelled"
)

var (
	ErrNotFound  = errors.New("not found")
	ErrConflict  = errors.New("changed by someone else; reload and try again")
	ErrDuplicate = errors.New("duplicate")
)

// EngineVerdict is what ONE verification engine concluded (kept as evidence).
type EngineVerdict struct {
	Engine    string   `json:"engine" bson:"engine"`
	Available bool     `json:"available" bson:"available"` // false = the engine could not be reached / failed
	Verdict   string   `json:"verdict" bson:"verdict"`     // confirmed | contradicted | not_checkable | error
	Method    string   `json:"method,omitempty" bson:"method,omitempty"`
	Computed  string   `json:"computed,omitempty" bson:"computed,omitempty"`
	Matching  []string `json:"matching_options,omitempty" bson:"matching_options,omitempty"`
	Evidence  []string `json:"evidence,omitempty" bson:"evidence,omitempty"`
	Error     string   `json:"error,omitempty" bson:"error,omitempty"`
}

// VerificationDetails is the stored evidence for the final status.
type VerificationDetails struct {
	Status    string         `json:"status" bson:"status"`
	Reason    string         `json:"reason" bson:"reason"`
	Rust      *EngineVerdict `json:"rust,omitempty" bson:"rust,omitempty"`
	Cpp       *EngineVerdict `json:"cpp,omitempty" bson:"cpp,omitempty"`
	Check     map[string]any `json:"check,omitempty" bson:"check,omitempty"` // the machine-checkable relation that accompanied the question
	CheckedAt time.Time      `json:"checked_at" bson:"checked_at"`
}

// AnswerChange records every change of the answer key (nothing is replaced silently).
type AnswerChange struct {
	At     time.Time `json:"at" bson:"at"`
	From   string    `json:"from" bson:"from"`
	To     string    `json:"to" bson:"to"`
	By     string    `json:"by" bson:"by"` // "teacher" or "system"
	Reason string    `json:"reason" bson:"reason"`
}

// Question is one generated MCQ.
type Question struct {
	ID                  string              `json:"id" bson:"_id"`
	SetID               string              `json:"set_id" bson:"set_id"`
	JobID               string              `json:"job_id" bson:"job_id"`
	Owner               string              `json:"-" bson:"owner"`
	Number              int                 `json:"number" bson:"number"` // position inside the set (1-based)
	ClassID             string              `json:"class_id" bson:"class_id"`
	SubjectID           string              `json:"subject_id" bson:"subject_id"`
	ChapterID           string              `json:"chapter_id" bson:"chapter_id"`
	TopicID             string              `json:"topic_id" bson:"topic_id"` // "" = none
	Difficulty          int                 `json:"difficulty" bson:"difficulty"`
	QuestionType        string              `json:"question_type" bson:"question_type"`
	QuestionText        string              `json:"question_text" bson:"question_text"`
	OptionA             string              `json:"option_a" bson:"option_a"`
	OptionB             string              `json:"option_b" bson:"option_b"`
	OptionC             string              `json:"option_c" bson:"option_c"`
	OptionD             string              `json:"option_d" bson:"option_d"`
	ProposedAnswer      string              `json:"proposed_correct_answer" bson:"proposed_correct_answer"`
	FinalVerifiedAnswer string              `json:"final_verified_answer" bson:"final_verified_answer"` // "" until established
	Explanation         string              `json:"explanation" bson:"explanation"`
	VerificationStatus  string              `json:"verification_status" bson:"verification_status"`
	Verification        VerificationDetails `json:"verification_details" bson:"verification_details"`
	GenerationModel     string              `json:"generation_model" bson:"generation_model"`
	GenerationProvider  string              `json:"generation_provider,omitempty" bson:"generation_provider,omitempty"` // which AI provider wrote it (gemini | openai | groq ...); empty on older questions
	ReviewStatus        string              `json:"teacher_review_status" bson:"teacher_review_status"`
	AnswerHistory       []AnswerChange      `json:"answer_history" bson:"answer_history"`
	TextKey             string              `json:"-" bson:"text_key"`
	Version             int                 `json:"version" bson:"version"`
	CreatedAt           time.Time           `json:"created_at" bson:"created_at"`
	UpdatedAt           time.Time           `json:"updated_at" bson:"updated_at"`
}

// Options returns the four options in order.
func (q Question) Options() map[string]string {
	return map[string]string{"A": q.OptionA, "B": q.OptionB, "C": q.OptionC, "D": q.OptionD}
}

// Key is the answer used for scoring: the established final answer when there is one, otherwise the proposed answer.
func (q Question) Key() string {
	if q.FinalVerifiedAnswer != "" {
		return q.FinalVerifiedAnswer
	}
	return q.ProposedAnswer
}

// KeyBasis tells where the key comes from (shown in the teacher's answer key).
func (q Question) KeyBasis() string {
	for _, c := range q.AnswerHistory {
		if c.By == "teacher" {
			return "teacher_confirmed"
		}
	}
	if q.FinalVerifiedAnswer != "" {
		return "verified"
	}
	return "proposed_by_ai"
}

// Counts summarises a set's questions by verification status.
type Counts struct {
	Total             int `json:"total" bson:"total"`
	Verified          int `json:"verified" bson:"verified"`
	NeedsReview       int `json:"needs_review" bson:"needs_review"`
	Unverified        int `json:"unverified" bson:"unverified"`
	VerificationError int `json:"verification_error" bson:"verification_error"`
	Rejected          int `json:"rejected" bson:"rejected"`
}

// Set is a Question Set: the organised result of one generation.
type Set struct {
	ID             string    `json:"id" bson:"_id"`
	Owner          string    `json:"-" bson:"owner"`
	JobID          string    `json:"job_id" bson:"job_id"`
	Title          string    `json:"title" bson:"title"`
	ClassID        string    `json:"class_id" bson:"class_id"`
	SubjectID      string    `json:"subject_id" bson:"subject_id"`
	ChapterID      string    `json:"chapter_id" bson:"chapter_id"`
	TopicID        string    `json:"topic_id" bson:"topic_id"`
	Difficulty     int       `json:"difficulty" bson:"difficulty"`
	RequestedCount int       `json:"requested_count" bson:"requested_count"`
	Counts         Counts    `json:"counts" bson:"counts"`
	Status         string    `json:"status" bson:"status"`
	Saved          bool      `json:"saved" bson:"saved"`
	Version        int       `json:"version" bson:"version"`
	CreatedAt      time.Time `json:"created_at" bson:"created_at"`
	UpdatedAt      time.Time `json:"updated_at" bson:"updated_at"`
}

// JobError is one problem met while generating (shown to the teacher in plain words).
type JobError struct {
	At      time.Time `json:"at" bson:"at"`
	Number  int       `json:"question_number" bson:"question_number"`
	Code    string    `json:"code" bson:"code"`
	Message string    `json:"message" bson:"message"`
}

// Job is one generation request and its progress.
type Job struct {
	ID         string     `json:"id" bson:"_id"`
	Owner      string     `json:"-" bson:"owner"`
	RequestID  string     `json:"request_id" bson:"request_id"` // client idempotency key
	Status     string     `json:"status" bson:"status"`
	ClassID    string     `json:"class_id" bson:"class_id"`
	SubjectID  string     `json:"subject_id" bson:"subject_id"`
	ChapterID  string     `json:"chapter_id" bson:"chapter_id"`
	TopicID    string     `json:"topic_id" bson:"topic_id"`
	Difficulty int        `json:"difficulty" bson:"difficulty"`
	Requested  int        `json:"requested" bson:"requested"`
	Generated  int        `json:"generated" bson:"generated"` // questions saved
	Duplicates int        `json:"duplicates_skipped" bson:"duplicates_skipped"`
	Failed     int        `json:"failed_attempts" bson:"failed_attempts"`
	Counts     Counts     `json:"counts" bson:"counts"`
	SetID      string     `json:"set_id" bson:"set_id"`
	Message    string     `json:"message" bson:"message"`
	Errors     []JobError `json:"errors" bson:"errors"`
	CreatedAt  time.Time  `json:"created_at" bson:"created_at"`
	UpdatedAt  time.Time  `json:"updated_at" bson:"updated_at"`
	StartedAt  *time.Time `json:"started_at" bson:"started_at"`
	FinishedAt *time.Time `json:"finished_at" bson:"finished_at"`
	Resumes    int        `json:"resumes,omitempty" bson:"resumes,omitempty"` // how many times a stopped job was continued for its remaining questions
}

func (j Job) Active() bool { return j.Status == JobQueued || j.Status == JobRunning }

// AttemptResult is one graded answer (the answer key is copied at submission, so later edits never change a past score).
type AttemptResult struct {
	QuestionID string `json:"question_id" bson:"question_id"`
	Number     int    `json:"number" bson:"number"`
	Chosen     string `json:"chosen" bson:"chosen"` // "" = unanswered
	Correct    string `json:"correct" bson:"correct"`
	IsCorrect  bool   `json:"is_correct" bson:"is_correct"`
	KeyBasis   string `json:"key_basis" bson:"key_basis"`
}

// Attempt is one run of a test.
type Attempt struct {
	ID          string            `json:"id" bson:"_id"`
	Owner       string            `json:"-" bson:"owner"`
	SetID       string            `json:"set_id" bson:"set_id"`
	Status      string            `json:"status" bson:"status"` // in_progress | submitted
	QuestionIDs []string          `json:"question_ids" bson:"question_ids"`
	Answers     map[string]string `json:"answers" bson:"answers"`
	Results     []AttemptResult   `json:"results,omitempty" bson:"results,omitempty"`
	Total       int               `json:"total" bson:"total"`
	Correct     int               `json:"correct" bson:"correct"`
	Wrong       int               `json:"wrong" bson:"wrong"`
	Unanswered  int               `json:"unanswered" bson:"unanswered"`
	Version     int               `json:"version" bson:"version"`
	StartedAt   time.Time         `json:"started_at" bson:"started_at"`
	SubmittedAt *time.Time        `json:"submitted_at" bson:"submitted_at"`
	UpdatedAt   time.Time         `json:"updated_at" bson:"updated_at"`
}

// QFilter selects questions. Every non-empty field narrows the result (all filters work together, AND).
type QFilter struct {
	SetID              string
	ClassID            string
	SubjectID          string
	ChapterID          string
	TopicID            string
	Difficulty         int // 0 = any
	VerificationStatus string
	ReviewStatus       string
	CreatedFrom        time.Time // UTC, inclusive (zero = open)
	CreatedTo          time.Time // UTC, exclusive (zero = open)
	Text               string    // substring of the question text
	Limit, Skip        int
	InSetOrder         bool // sort by Number (inside a set); default is newest first
}

// SFilter selects sets.
type SFilter struct {
	ClassID, SubjectID, ChapterID, TopicID string
	Difficulty                             int
	SavedOnly                              bool
	CreatedFrom, CreatedTo                 time.Time
	Limit, Skip                            int
}

// Store persists everything. All methods are scoped to one owner (the signed-in teacher).
type Store interface {
	InsertQuestion(ctx context.Context, q Question) error // ErrDuplicate if the same question text already exists
	GetQuestion(ctx context.Context, owner, id string) (Question, error)
	SearchQuestions(ctx context.Context, owner string, f QFilter) ([]Question, int, error)
	UpdateQuestion(ctx context.Context, q Question) error // optimistic: stored version must equal q.Version-1
	DeleteSetQuestions(ctx context.Context, owner, setID string) (int, error)

	CreateSet(ctx context.Context, s Set) error
	GetSet(ctx context.Context, owner, id string) (Set, error)
	ListSets(ctx context.Context, owner string, f SFilter) ([]Set, int, error)
	UpdateSet(ctx context.Context, s Set) error
	DeleteSet(ctx context.Context, owner, id string) error

	CreateJob(ctx context.Context, j Job) error
	GetJob(ctx context.Context, owner, id string) (Job, error)
	UpdateJob(ctx context.Context, j Job) error
	ListJobs(ctx context.Context, owner string, limit int) ([]Job, error)
	FindJobByRequest(ctx context.Context, owner, requestID string) (Job, error)
	ActiveJob(ctx context.Context, owner string) (Job, error) // ErrNotFound when none
	// InterruptActiveJobs marks every queued/running job as failed (the low-level primitive; start-up uses RecoverInterrupted, which
	// also releases the sets and keeps the questions that were already saved).
	InterruptActiveJobs(ctx context.Context, at time.Time) (int, error)
	// ListActiveJobs returns every queued/running job of every owner (start-up recovery only).
	ListActiveJobs(ctx context.Context) ([]Job, error)

	CreateAttempt(ctx context.Context, a Attempt) error
	GetAttempt(ctx context.Context, owner, id string) (Attempt, error)
	UpdateAttempt(ctx context.Context, a Attempt) error
	ListAttempts(ctx context.Context, owner, setID string, limit int) ([]Attempt, error)

	Ping(ctx context.Context) error
}

// TextKey identifies a question's wording for duplicate protection: letters, digits, vowel signs and mathematical symbols only, lower-cased, hashed.
func TextKey(text string) string {
	var b strings.Builder
	rs := []rune(strings.ToLower(norm.NFKC.String(text)))
	for i, r := range rs {
		// letters, digits, Bengali vowel signs (marks) and the characters that carry meaning in mathematics are kept, so that
		// "-3" and "3", "1/2" and "12" or "x^2-4" and "x^2+4" are different texts.
		switch {
		case unicode.IsLetter(r) || unicode.IsDigit(r) || unicode.IsMark(r) || strings.ContainsRune("{}+-*/^=<>%\u221a\u2220\u00b0", r):
			b.WriteRune(r)
		case r == '.' && i > 0 && i < len(rs)-1 && unicode.IsDigit(rs[i-1]) && unicode.IsDigit(rs[i+1]):
			b.WriteRune(r)
		}
	}
	sum := sha256.Sum256([]byte(b.String()))
	return hex.EncodeToString(sum[:])
}

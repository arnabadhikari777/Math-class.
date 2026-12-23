// Package curriculum is the academic category system: Class -> Subject -> Chapter -> Topic.
//
// Root cause of the old category/search problems (Phase 1.1 and earlier): the bank only stored the free-text strings
// "subject" and "topic" on each question and filtered them with a case-insensitive regular expression. There was no
// class level, no chapter level, no identity (a rename or a typo orphaned every question), no uniqueness (the same subject
// could exist under many spellings) and no parent/child relationship, so "Class 5 -> Mathematics -> Chapter X" could not
// even be expressed. Here every category is a record with a stable id and an explicit parent; questions reference ids,
// never names, so renaming never breaks anything.
//
// The curriculum itself is DATA (entered by the teacher or imported from a documented JSON file). Nothing in this package
// invents chapter lists or claims that a curriculum is official.
package curriculum

import (
	"context"
	"errors"
	"strings"
	"time"
	"unicode"

	"golang.org/x/text/unicode/norm"
)

// CollectionName is the HQM-owned MongoDB collection of academic categories. It is unrelated to Math Class's Image Library
// "bank_categories" (a separate SQLite table in another application).
const CollectionName = "hqm_categories"

type Kind string

const (
	KindClass   Kind = "class"
	KindSubject Kind = "subject"
	KindChapter Kind = "chapter"
	KindTopic   Kind = "topic"
)

const (
	StatusActive   = "active"
	StatusArchived = "archived"

	SourceAuto    = "auto"    // created by the system (the class records)
	SourceTeacher = "teacher" // typed by the teacher
	SourceImport  = "import"  // created from an imported curriculum file

	MinClass = 1
	MaxClass = 12
	// OtherClass is Math Class's "OTHER".
	OtherClass = 13

	MaxNameLen = 120
	MaxDescLen = 1000
)

var (
	ErrNotFound   = errors.New("category not found")
	ErrDuplicate  = errors.New("a category with this name already exists here")
	ErrConflict   = errors.New("the category was changed by someone else; reload and try again")
	ErrInvalid    = errors.New("invalid category")
	ErrInUse      = errors.New("the category still contains questions or sub-categories")
	ErrInactive   = errors.New("the category is archived")
	ErrWrongChain = errors.New("the selected class, subject, chapter and topic do not belong together")
)

// Level returns the depth of a kind: class 0, subject 1, chapter 2, topic 3 (-1 = unknown).
func (k Kind) Level() int {
	switch k {
	case KindClass:
		return 0
	case KindSubject:
		return 1
	case KindChapter:
		return 2
	case KindTopic:
		return 3
	}
	return -1
}

// ParentKind is the kind a category of kind k must hang under ("" for a class).
func (k Kind) ParentKind() Kind {
	switch k {
	case KindSubject:
		return KindClass
	case KindChapter:
		return KindSubject
	case KindTopic:
		return KindChapter
	}
	return ""
}

func (k Kind) Valid() bool { return k.Level() >= 0 }

// Category is one node of the academic tree.
type Category struct {
	ID          string    `json:"id" bson:"_id"`
	Owner       string    `json:"-" bson:"owner"`
	Kind        Kind      `json:"kind" bson:"kind"`
	ParentID    string    `json:"parent_id" bson:"parent_id"` // "" for a class
	ClassID     string    `json:"class_id" bson:"class_id"`   // ancestors (a class's own id for itself); kept in step by moves
	SubjectID   string    `json:"subject_id" bson:"subject_id"`
	ChapterID   string    `json:"chapter_id" bson:"chapter_id"`
	Name        string    `json:"name" bson:"name"`
	NameKey     string    `json:"-" bson:"name_key"`
	ClassNumber int       `json:"class_number,omitempty" bson:"class_number,omitempty"`
	Description string    `json:"description" bson:"description"`
	Order       int       `json:"order" bson:"order"`
	Status      string    `json:"status" bson:"status"`
	ArchivedBy  string    `json:"archived_by,omitempty" bson:"archived_by,omitempty"` // id of the ancestor whose archiving archived this one
	Source      string    `json:"source" bson:"source"`
	Version     int       `json:"version" bson:"version"`
	CreatedAt   time.Time `json:"created_at" bson:"created_at"`
	UpdatedAt   time.Time `json:"updated_at" bson:"updated_at"`

	// filled in by the service, never stored
	QuestionCount int    `json:"question_count" bson:"-"`
	ChildCount    int    `json:"child_count" bson:"-"`
	Path          string `json:"path,omitempty" bson:"-"`
}

// Ancestors are the stable ids a question stores for its category.
type Ancestors struct {
	ClassID   string
	SubjectID string
	ChapterID string
}

// Filter selects categories. Empty fields do not filter. Archived categories are hidden unless IncludeArchived.
type Filter struct {
	Kind            Kind
	ParentID        string
	ClassID         string
	SubjectID       string
	ChapterID       string
	Q               string // substring of the name (case-insensitive)
	IncludeArchived bool
}

// Store persists categories. All methods are scoped to one owner (the signed-in teacher).
type Store interface {
	Insert(ctx context.Context, c Category) error
	Get(ctx context.Context, owner, id string) (Category, error)
	List(ctx context.Context, owner string, f Filter) ([]Category, error)
	// Update replaces the category if its stored version is still c.Version-1 (optimistic lock).
	Update(ctx context.Context, c Category) error
	Delete(ctx context.Context, owner, id string) error
}

// QuestionRefs is what the category system needs to know about questions (implemented by the question store). Questions
// reference categories by id only.
type QuestionRefs interface {
	// CountsBy returns, per category id of the given kind, how many questions reference it.
	CountsBy(ctx context.Context, owner string, kind Kind) (map[string]int, error)
	// CountIn counts the questions that reference one category.
	CountIn(ctx context.Context, owner string, kind Kind, id string) (int, error)
	// Reassign rewrites the ancestor ids stored on every question under a category that moved.
	Reassign(ctx context.Context, owner string, kind Kind, id string, anc Ancestors) error
}

// NameKey is the identity of a name inside one parent: Unicode-normalised, lower-cased, whitespace collapsed.
// "  Fractions " and "fractions" are the same category; "Fractions" under another chapter is not.
func NameKey(name string) string {
	n := norm.NFKC.String(name)
	return strings.ToLower(strings.Join(strings.Fields(n), " "))
}

// CleanName trims and collapses whitespace and validates length and characters.
func CleanName(name string) (string, error) {
	n := strings.Join(strings.Fields(norm.NFC.String(name)), " ")
	if n == "" {
		return "", errors.New("the name must not be empty")
	}
	if len([]rune(n)) > MaxNameLen {
		return "", errors.New("the name is too long (maximum 120 characters)")
	}
	for _, r := range n {
		if unicode.IsControl(r) {
			return "", errors.New("the name contains invalid characters")
		}
	}
	return n, nil
}

func cleanDesc(d string) (string, error) {
	d = strings.TrimSpace(d)
	if len([]rune(d)) > MaxDescLen {
		return "", errors.New("the description is too long (maximum 1000 characters)")
	}
	for _, r := range d {
		if unicode.IsControl(r) && r != '\n' && r != '\t' {
			return "", errors.New("the description contains invalid characters")
		}
	}
	return d, nil
}

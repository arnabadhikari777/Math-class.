package curriculum

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
	"time"
)

// Service holds the category rules. It is the only code that creates, moves, archives or deletes categories.
type Service struct {
	Store Store
	Refs  QuestionRefs
	Now   func() time.Time
}

func NewService(st Store, refs QuestionRefs) *Service {
	return &Service{Store: st, Refs: refs, Now: func() time.Time { return time.Now().UTC() }}
}

func newID() string {
	b := make([]byte, 10)
	_, _ = rand.Read(b)
	return "cat-" + hex.EncodeToString(b)
}

// InUseError says exactly what stops a delete.
type InUseError struct{ Children, Questions int }

func (e *InUseError) Error() string {
	return fmt.Sprintf("the category still has %d sub-categories and %d questions", e.Children, e.Questions)
}
func (e *InUseError) Is(t error) bool { return t == ErrInUse }

// ---- classes ------------------------------------------------------------------------------------------------------

// classLabels are the class names Math Class uses (backend/utils/classes.py). Classes 1-5 stay as hidden records so
// that old questions keep their category; 13 is Math Class's "OTHER".
var classLabels = map[int]string{6: "SIX", 7: "SEVEN", 8: "EIGHT", 9: "NINE", 10: "TEN", 11: "11ᵗʰ", 12: "12ᵗʰ", 13: "OTHER"}

// ClassLabel is the display name of a class number.
func ClassLabel(n int) string {
	if l, ok := classLabels[n]; ok {
		return l
	}
	return fmt.Sprintf("Class %d", n)
}

// EnsureClasses creates the class records that do not exist yet and renames older "Class N" records. They are structural, not
// curriculum content. Safe to call on every request (a unique index makes it idempotent even when two requests race).
func (s *Service) EnsureClasses(ctx context.Context, owner string) error {
	existing, err := s.Store.List(ctx, owner, Filter{Kind: KindClass, IncludeArchived: true})
	if err != nil {
		return err
	}
	have := map[int]bool{}
	for _, c := range existing {
		have[c.ClassNumber] = true
	}
	now := s.Now()
	for _, c := range existing {
		want := ClassLabel(c.ClassNumber)
		if c.Source != SourceAuto || c.ClassNumber < MinClass || c.Name == want {
			continue
		}
		c.Name, c.NameKey, c.Version, c.UpdatedAt = want, NameKey(want), c.Version+1, now
		if err := s.Store.Update(ctx, c); err != nil && !errors.Is(err, ErrConflict) {
			return err
		}
	}
	for n := MinClass; n <= OtherClass; n++ {
		if have[n] {
			continue
		}
		id := newID()
		name := ClassLabel(n)
		c := Category{ID: id, Owner: owner, Kind: KindClass, ClassID: id, Name: name, NameKey: NameKey(name), ClassNumber: n, Order: n,
			Status: StatusActive, Source: SourceAuto, Version: 1, CreatedAt: now, UpdatedAt: now}
		if err := s.Store.Insert(ctx, c); err != nil && !errors.Is(err, ErrDuplicate) {
			return err
		}
	}
	return nil
}

// ---- create / read --------------------------------------------------------------------------------------------------

type CreateInput struct {
	Kind        Kind
	ParentID    string
	Name        string
	Description string
	Order       *int
	Source      string
}

func ancestorsFor(parent Category, kind Kind, id string) (cls, sub, chap string) {
	switch kind {
	case KindSubject:
		return parent.ID, "", ""
	case KindChapter:
		return parent.ClassID, parent.ID, ""
	case KindTopic:
		return parent.ClassID, parent.SubjectID, parent.ID
	}
	return id, "", ""
}

func (s *Service) Create(ctx context.Context, owner string, in CreateInput) (Category, error) {
	if !in.Kind.Valid() || in.Kind == KindClass {
		return Category{}, fmt.Errorf("%w: only subjects, chapters and topics can be added (classes are created automatically)", ErrInvalid)
	}
	name, err := CleanName(in.Name)
	if err != nil {
		return Category{}, fmt.Errorf("%w: %v", ErrInvalid, err)
	}
	desc, err := cleanDesc(in.Description)
	if err != nil {
		return Category{}, fmt.Errorf("%w: %v", ErrInvalid, err)
	}
	if err := s.EnsureClasses(ctx, owner); err != nil {
		return Category{}, err
	}
	parent, err := s.Store.Get(ctx, owner, in.ParentID)
	if err != nil {
		if errors.Is(err, ErrNotFound) {
			return Category{}, fmt.Errorf("%w: the parent category does not exist", ErrInvalid)
		}
		return Category{}, err
	}
	if parent.Kind != in.Kind.ParentKind() {
		return Category{}, fmt.Errorf("%w: a %s must be added under a %s", ErrInvalid, in.Kind, in.Kind.ParentKind())
	}
	if parent.Status != StatusActive {
		return Category{}, fmt.Errorf("%w: the parent %s is archived", ErrInactive, parent.Kind)
	}
	order := 0
	if in.Order != nil {
		order = *in.Order
	} else {
		order = s.nextOrder(ctx, owner, parent.ID)
	}
	src := in.Source
	if src == "" {
		src = SourceTeacher
	}
	now := s.Now()
	id := newID()
	cls, sub, chap := ancestorsFor(parent, in.Kind, id)
	c := Category{ID: id, Owner: owner, Kind: in.Kind, ParentID: parent.ID, ClassID: cls, SubjectID: sub, ChapterID: chap,
		Name: name, NameKey: NameKey(name), Description: desc, Order: order, Status: StatusActive, Source: src, Version: 1, CreatedAt: now, UpdatedAt: now}
	if err := s.Store.Insert(ctx, c); err != nil {
		return Category{}, err
	}
	return c, nil
}

func (s *Service) nextOrder(ctx context.Context, owner, parentID string) int {
	sibs, err := s.Store.List(ctx, owner, Filter{ParentID: parentID, IncludeArchived: true})
	if err != nil {
		return 0
	}
	max := 0
	for _, c := range sibs {
		if c.Order > max {
			max = c.Order
		}
	}
	return max + 1
}

func (s *Service) Get(ctx context.Context, owner, id string) (Category, error) {
	c, err := s.Store.Get(ctx, owner, id)
	if err != nil {
		return c, err
	}
	out, err := s.decorate(ctx, owner, []Category{c}, true)
	if err != nil {
		return c, err
	}
	return out[0], nil
}

// List returns categories matching f. With counts, each carries its question and child counts and its readable path.
func (s *Service) List(ctx context.Context, owner string, f Filter, withCounts bool) ([]Category, error) {
	if f.Kind == KindClass || f.Kind == "" {
		if err := s.EnsureClasses(ctx, owner); err != nil {
			return nil, err
		}
	}
	cs, err := s.Store.List(ctx, owner, f)
	if err != nil {
		return nil, err
	}
	return s.decorate(ctx, owner, cs, withCounts)
}

func (s *Service) decorate(ctx context.Context, owner string, cs []Category, counts bool) ([]Category, error) {
	if len(cs) == 0 {
		return []Category{}, nil
	}
	all, err := s.Store.List(ctx, owner, Filter{IncludeArchived: true})
	if err != nil {
		return nil, err
	}
	byID := make(map[string]Category, len(all))
	children := map[string]int{}
	for _, c := range all {
		byID[c.ID] = c
		if c.ParentID != "" {
			children[c.ParentID]++
		}
	}
	var qc = map[Kind]map[string]int{}
	if counts && s.Refs != nil {
		for _, c := range cs {
			if _, ok := qc[c.Kind]; ok {
				continue
			}
			m, err := s.Refs.CountsBy(ctx, owner, c.Kind)
			if err != nil {
				return nil, err
			}
			qc[c.Kind] = m
		}
	}
	for i := range cs {
		cs[i].Path = pathOf(cs[i], byID)
		if counts {
			cs[i].ChildCount = children[cs[i].ID]
			cs[i].QuestionCount = qc[cs[i].Kind][cs[i].ID]
		}
	}
	return cs, nil
}

func pathOf(c Category, byID map[string]Category) string {
	var parts []string
	seen := 0
	for cur, ok := c, true; ok && seen < 5; seen++ {
		parts = append([]string{cur.Name}, parts...)
		if cur.ParentID == "" {
			break
		}
		cur, ok = byID[cur.ParentID]
	}
	return strings.Join(parts, " › ")
}

// ---- update / move ------------------------------------------------------------------------------------------------

type Patch struct {
	Name        *string
	Description *string
	Order       *int
	ParentID    *string // a different valid parent moves the category (and everything under it)
	Version     *int    // the version the editor saw (optional; protects against two open editors)
}

func (s *Service) Update(ctx context.Context, owner, id string, p Patch) (Category, error) {
	c, err := s.Store.Get(ctx, owner, id)
	if err != nil {
		return Category{}, err
	}
	if p.Version != nil && *p.Version != c.Version {
		return Category{}, ErrConflict
	}
	orig := c
	if p.Name != nil {
		n, err := CleanName(*p.Name)
		if err != nil {
			return Category{}, fmt.Errorf("%w: %v", ErrInvalid, err)
		}
		if c.Kind == KindClass {
			return Category{}, fmt.Errorf("%w: a class cannot be renamed", ErrInvalid)
		}
		c.Name, c.NameKey = n, NameKey(n)
	}
	if p.Description != nil {
		d, err := cleanDesc(*p.Description)
		if err != nil {
			return Category{}, fmt.Errorf("%w: %v", ErrInvalid, err)
		}
		c.Description = d
	}
	if p.Order != nil {
		c.Order = *p.Order
	}
	moved := false
	if p.ParentID != nil && *p.ParentID != c.ParentID {
		if c.Kind == KindClass {
			return Category{}, fmt.Errorf("%w: a class cannot be moved", ErrInvalid)
		}
		np, err := s.Store.Get(ctx, owner, *p.ParentID)
		if err != nil {
			return Category{}, fmt.Errorf("%w: the new parent does not exist", ErrInvalid)
		}
		if np.Kind != c.Kind.ParentKind() {
			return Category{}, fmt.Errorf("%w: a %s can only be moved under a %s", ErrInvalid, c.Kind, c.Kind.ParentKind())
		}
		if np.Status != StatusActive {
			return Category{}, fmt.Errorf("%w: the new parent is archived", ErrInactive)
		}
		c.ParentID = np.ID
		c.ClassID, c.SubjectID, c.ChapterID = ancestorsFor(np, c.Kind, c.ID)
		if p.Order == nil {
			c.Order = s.nextOrder(ctx, owner, np.ID)
		}
		moved = true
	}
	c.UpdatedAt, c.Version = s.Now(), orig.Version+1
	if err := s.Store.Update(ctx, c); err != nil {
		return Category{}, err
	}
	if moved {
		if err := s.afterMove(ctx, owner, c); err != nil {
			return c, fmt.Errorf("the category moved but updating its contents failed (repeat the move to finish): %w", err)
		}
	}
	return s.Get(ctx, owner, id)
}

// afterMove keeps the denormalised ancestor ids of descendants and of questions in step. It is idempotent.
func (s *Service) afterMove(ctx context.Context, owner string, c Category) error {
	desc, err := s.descendants(ctx, owner, c)
	if err != nil {
		return err
	}
	for _, d := range desc {
		d.ClassID = c.ClassID
		if c.Kind == KindSubject {
			d.SubjectID = c.ID
		} else {
			d.SubjectID = c.SubjectID
		}
		if d.Kind == KindChapter {
			d.ChapterID = ""
		}
		d.UpdatedAt, d.Version = s.Now(), d.Version+1
		if err := s.Store.Update(ctx, d); err != nil {
			return err
		}
	}
	if s.Refs != nil {
		return s.Refs.Reassign(ctx, owner, c.Kind, c.ID, Ancestors{ClassID: c.ClassID, SubjectID: c.SubjectID, ChapterID: c.ChapterID})
	}
	return nil
}

func (s *Service) descendants(ctx context.Context, owner string, c Category) ([]Category, error) {
	f := Filter{IncludeArchived: true}
	switch c.Kind {
	case KindClass:
		f.ClassID = c.ID
	case KindSubject:
		f.SubjectID = c.ID
	case KindChapter:
		f.ChapterID = c.ID
	default:
		return nil, nil
	}
	all, err := s.Store.List(ctx, owner, f)
	if err != nil {
		return nil, err
	}
	out := all[:0]
	for _, d := range all {
		if d.ID != c.ID {
			out = append(out, d)
		}
	}
	return out, nil
}

// ---- archive / restore / delete -----------------------------------------------------------------------------------

// Archive hides a category (and everything under it) from selection lists. Nothing is deleted; questions keep their references.
func (s *Service) Archive(ctx context.Context, owner, id string) (Category, error) {
	c, err := s.Store.Get(ctx, owner, id)
	if err != nil {
		return Category{}, err
	}
	if c.Status == StatusArchived {
		return s.Get(ctx, owner, id)
	}
	desc, err := s.descendants(ctx, owner, c)
	if err != nil {
		return Category{}, err
	}
	for _, d := range desc {
		if d.Status == StatusActive {
			d.Status, d.ArchivedBy, d.UpdatedAt, d.Version = StatusArchived, id, s.Now(), d.Version+1
			if err := s.Store.Update(ctx, d); err != nil {
				return Category{}, err
			}
		}
	}
	c.Status, c.ArchivedBy, c.UpdatedAt, c.Version = StatusArchived, "", s.Now(), c.Version+1
	if err := s.Store.Update(ctx, c); err != nil {
		return Category{}, err
	}
	return s.Get(ctx, owner, id)
}

// Restore makes an archived category active again, together with the descendants that were archived because of it.
func (s *Service) Restore(ctx context.Context, owner, id string) (Category, error) {
	c, err := s.Store.Get(ctx, owner, id)
	if err != nil {
		return Category{}, err
	}
	if c.Status != StatusArchived {
		return s.Get(ctx, owner, id)
	}
	if c.ParentID != "" {
		p, err := s.Store.Get(ctx, owner, c.ParentID)
		if err == nil && p.Status == StatusArchived {
			return Category{}, fmt.Errorf("%w: restore the %s first", ErrInactive, p.Kind)
		}
	}
	desc, err := s.descendants(ctx, owner, c)
	if err != nil {
		return Category{}, err
	}
	for _, d := range desc {
		if d.Status == StatusArchived && d.ArchivedBy == id {
			d.Status, d.ArchivedBy, d.UpdatedAt, d.Version = StatusActive, "", s.Now(), d.Version+1
			if err := s.Store.Update(ctx, d); err != nil {
				return Category{}, err
			}
		}
	}
	c.Status, c.ArchivedBy, c.UpdatedAt, c.Version = StatusActive, "", s.Now(), c.Version+1
	if err := s.Store.Update(ctx, c); err != nil {
		return Category{}, err
	}
	return s.Get(ctx, owner, id)
}

// Delete removes a category only when it has no sub-categories and no questions. Classes are never deleted (archive them).
func (s *Service) Delete(ctx context.Context, owner, id string) error {
	c, err := s.Store.Get(ctx, owner, id)
	if err != nil {
		return err
	}
	if c.Kind == KindClass {
		return fmt.Errorf("%w: a class cannot be deleted; archive it instead", ErrInvalid)
	}
	kids, err := s.Store.List(ctx, owner, Filter{ParentID: id, IncludeArchived: true})
	if err != nil {
		return err
	}
	qn := 0
	if s.Refs != nil {
		if qn, err = s.Refs.CountIn(ctx, owner, c.Kind, id); err != nil {
			return err
		}
	}
	if len(kids) > 0 || qn > 0 {
		return &InUseError{Children: len(kids), Questions: qn}
	}
	return s.Store.Delete(ctx, owner, id)
}

// ---- resolving a selection -----------------------------------------------------------------------------------------

// Resolved is a validated Class -> Subject -> Chapter -> Topic selection.
type Resolved struct {
	Class, Subject, Chapter, Topic *Category
}

// Resolve loads the selected categories and proves they belong together (the chapter is in the subject, the subject in the
// class ...). classID is required; a subject is required when a chapter is given, and so on. With requireActive, archived
// categories are refused (they cannot be used for new generation).
func (s *Service) Resolve(ctx context.Context, owner, classID, subjectID, chapterID, topicID string, requireActive bool) (Resolved, error) {
	var r Resolved
	load := func(id string, want Kind) (*Category, error) {
		c, err := s.Store.Get(ctx, owner, id)
		if err != nil {
			if errors.Is(err, ErrNotFound) {
				return nil, fmt.Errorf("%w: the selected %s does not exist", ErrNotFound, want)
			}
			return nil, err
		}
		if c.Kind != want {
			return nil, fmt.Errorf("%w: the selected %s is not a %s", ErrWrongChain, want, want)
		}
		if requireActive && c.Status != StatusActive {
			return nil, fmt.Errorf("%w: the selected %s is archived", ErrInactive, want)
		}
		return &c, nil
	}
	var err error
	if classID == "" {
		return r, fmt.Errorf("%w: choose a class", ErrInvalid)
	}
	if r.Class, err = load(classID, KindClass); err != nil {
		return r, err
	}
	if subjectID == "" {
		if chapterID != "" || topicID != "" {
			return r, fmt.Errorf("%w: choose a subject", ErrInvalid)
		}
		return r, nil
	}
	if r.Subject, err = load(subjectID, KindSubject); err != nil {
		return r, err
	}
	if r.Subject.ParentID != r.Class.ID {
		return r, fmt.Errorf("%w: the subject is not part of the selected class", ErrWrongChain)
	}
	if chapterID == "" {
		if topicID != "" {
			return r, fmt.Errorf("%w: choose a chapter", ErrInvalid)
		}
		return r, nil
	}
	if r.Chapter, err = load(chapterID, KindChapter); err != nil {
		return r, err
	}
	if r.Chapter.ParentID != r.Subject.ID {
		return r, fmt.Errorf("%w: the chapter is not part of the selected subject", ErrWrongChain)
	}
	if topicID == "" {
		return r, nil
	}
	if r.Topic, err = load(topicID, KindTopic); err != nil {
		return r, err
	}
	if r.Topic.ParentID != r.Chapter.ID {
		return r, fmt.Errorf("%w: the topic is not part of the selected chapter", ErrWrongChain)
	}
	return r, nil
}

// Labels are the CURRENT names of a question's categories (names are looked up by id every time, so a rename shows
// everywhere at once and nothing ever depends on a stored copy of a name). A category that no longer exists shows "".
type Labels struct {
	Class   string `json:"class"`
	Subject string `json:"subject"`
	Chapter string `json:"chapter"`
	Topic   string `json:"topic"`
	Path    string `json:"path"`
}

// Describe looks the names up. It never fails: missing categories simply have an empty name.
func (s *Service) Describe(ctx context.Context, owner, classID, subjectID, chapterID, topicID string) Labels {
	name := func(id string) string {
		if id == "" {
			return ""
		}
		c, err := s.Store.Get(ctx, owner, id)
		if err != nil {
			return ""
		}
		return c.Name
	}
	l := Labels{Class: name(classID), Subject: name(subjectID), Chapter: name(chapterID), Topic: name(topicID)}
	var parts []string
	for _, p := range []string{l.Class, l.Subject, l.Chapter, l.Topic} {
		if p != "" {
			parts = append(parts, p)
		}
	}
	l.Path = strings.Join(parts, " › ")
	return l
}

package curriculum

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
)

// ImportFormat is the documented curriculum import file (see docs/PHASE2_CATEGORY_SYSTEM.md). The file is TEACHER-SUPPLIED
// data: the application ships no chapter lists of its own and never labels imported data as an official curriculum.
const ImportFormat = "hqm-curriculum/1"

const (
	maxImportNodes    = 5000
	maxImportSubjects = 30
	maxImportChapters = 200
	maxImportTopics   = 100
)

type ImportDoc struct {
	Format  string        `json:"format"`
	Source  string        `json:"source,omitempty"` // free text: where the teacher got the list (not verified, not shown as "official")
	Classes []ImportClass `json:"classes"`
}

type ImportClass struct {
	Class    int             `json:"class"`
	Subjects []ImportSubject `json:"subjects"`
}

type ImportSubject struct {
	Name        string          `json:"name"`
	Description string          `json:"description,omitempty"`
	Chapters    []ImportChapter `json:"chapters,omitempty"`
}

type ImportChapter struct {
	Name        string        `json:"name"`
	Description string        `json:"description,omitempty"`
	Topics      []ImportTopic `json:"topics,omitempty"`
}

// ImportTopic accepts either a plain string or {"name": ..., "description": ...}.
type ImportTopic struct {
	Name        string `json:"name"`
	Description string `json:"description,omitempty"`
}

func (t *ImportTopic) UnmarshalJSON(b []byte) error {
	var s string
	if err := json.Unmarshal(b, &s); err == nil {
		t.Name = s
		return nil
	}
	type plain ImportTopic
	var p plain
	if err := json.Unmarshal(b, &p); err != nil {
		return err
	}
	*t = ImportTopic(p)
	return nil
}

type ImportReport struct {
	Created  map[string]int `json:"created"`
	Existing int            `json:"already_existed"`
	Errors   []string       `json:"errors"`
}

// Import creates the subjects, chapters and topics of a document under the right classes. It is idempotent: an item that
// already exists (same name under the same parent) is left alone and counted, never duplicated and never overwritten.
func (s *Service) Import(ctx context.Context, owner string, doc ImportDoc) (ImportReport, error) {
	rep := ImportReport{Created: map[string]int{"subject": 0, "chapter": 0, "topic": 0}, Errors: []string{}}
	if doc.Format != ImportFormat {
		return rep, fmt.Errorf("%w: format must be %q", ErrInvalid, ImportFormat)
	}
	nodes := 0
	for _, c := range doc.Classes {
		nodes += len(c.Subjects)
		for _, sub := range c.Subjects {
			nodes += len(sub.Chapters)
			for _, ch := range sub.Chapters {
				nodes += len(ch.Topics)
			}
		}
	}
	if nodes == 0 {
		return rep, fmt.Errorf("%w: the file contains no subjects", ErrInvalid)
	}
	if nodes > maxImportNodes {
		return rep, fmt.Errorf("%w: the file has more than %d items", ErrInvalid, maxImportNodes)
	}
	if err := s.EnsureClasses(ctx, owner); err != nil {
		return rep, err
	}
	classes, err := s.Store.List(ctx, owner, Filter{Kind: KindClass, IncludeArchived: true})
	if err != nil {
		return rep, err
	}
	byNum := map[int]Category{}
	for _, c := range classes {
		byNum[c.ClassNumber] = c
	}
	get := func(parent Category, kind Kind, name, desc string) (Category, bool) {
		n, err := CleanName(name)
		if err != nil {
			rep.Errors = append(rep.Errors, fmt.Sprintf("%s %q: %v", kind, name, err))
			return Category{}, false
		}
		sibs, err := s.Store.List(ctx, owner, Filter{ParentID: parent.ID, Kind: kind, IncludeArchived: true})
		if err != nil {
			rep.Errors = append(rep.Errors, err.Error())
			return Category{}, false
		}
		for _, x := range sibs {
			if x.NameKey == NameKey(n) {
				rep.Existing++
				return x, true
			}
		}
		c, err := s.Create(ctx, owner, CreateInput{Kind: kind, ParentID: parent.ID, Name: n, Description: desc, Source: SourceImport})
		if errors.Is(err, ErrDuplicate) { // lost a race: the other request created it
			rep.Existing++
			sibs, _ := s.Store.List(ctx, owner, Filter{ParentID: parent.ID, Kind: kind, IncludeArchived: true})
			for _, x := range sibs {
				if x.NameKey == NameKey(n) {
					return x, true
				}
			}
		}
		if err != nil {
			rep.Errors = append(rep.Errors, fmt.Sprintf("%s %q: %v", kind, n, err))
			return Category{}, false
		}
		rep.Created[string(kind)]++
		return c, true
	}
	for _, ic := range doc.Classes {
		cls, ok := byNum[ic.Class]
		if !ok {
			rep.Errors = append(rep.Errors, fmt.Sprintf("class %d is not between %d and %d", ic.Class, MinClass, MaxClass))
			continue
		}
		if len(ic.Subjects) > maxImportSubjects {
			rep.Errors = append(rep.Errors, fmt.Sprintf("class %d: more than %d subjects", ic.Class, maxImportSubjects))
			continue
		}
		for _, is := range ic.Subjects {
			sub, ok := get(cls, KindSubject, is.Name, is.Description)
			if !ok {
				continue
			}
			if len(is.Chapters) > maxImportChapters {
				rep.Errors = append(rep.Errors, fmt.Sprintf("subject %q: more than %d chapters", is.Name, maxImportChapters))
				continue
			}
			for _, ich := range is.Chapters {
				ch, ok := get(sub, KindChapter, ich.Name, ich.Description)
				if !ok {
					continue
				}
				if len(ich.Topics) > maxImportTopics {
					rep.Errors = append(rep.Errors, fmt.Sprintf("chapter %q: more than %d topics", ich.Name, maxImportTopics))
					continue
				}
				for _, it := range ich.Topics {
					get(ch, KindTopic, it.Name, it.Description)
				}
			}
		}
	}
	return rep, nil
}

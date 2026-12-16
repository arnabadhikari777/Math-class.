package curriculum

import (
	"context"
	"sort"
	"strings"
	"sync"
)

// Memory is the in-process store used by development mode and by tests.
type Memory struct {
	mu sync.Mutex
	m  map[string]Category
}

func NewMemory() *Memory { return &Memory{m: map[string]Category{}} }

func (s *Memory) Insert(_ context.Context, c Category) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, o := range s.m {
		if o.Owner == c.Owner && o.Kind == c.Kind && o.ParentID == c.ParentID && o.NameKey == c.NameKey {
			return ErrDuplicate
		}
	}
	s.m[c.ID] = c
	return nil
}

func (s *Memory) Get(_ context.Context, owner, id string) (Category, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	c, ok := s.m[id]
	if !ok || c.Owner != owner {
		return Category{}, ErrNotFound
	}
	return c, nil
}

func (s *Memory) List(_ context.Context, owner string, f Filter) ([]Category, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	var out []Category
	q := strings.ToLower(strings.TrimSpace(f.Q))
	for _, c := range s.m {
		if c.Owner != owner || !f.match(c, q) {
			continue
		}
		out = append(out, c)
	}
	sortCategories(out)
	return out, nil
}

func (f Filter) match(c Category, q string) bool {
	switch {
	case f.Kind != "" && c.Kind != f.Kind:
		return false
	case f.ParentID != "" && c.ParentID != f.ParentID:
		return false
	case f.ClassID != "" && c.ClassID != f.ClassID:
		return false
	case f.SubjectID != "" && c.SubjectID != f.SubjectID:
		return false
	case f.ChapterID != "" && c.ChapterID != f.ChapterID:
		return false
	case !f.IncludeArchived && c.Status == StatusArchived:
		return false
	case q != "" && !strings.Contains(strings.ToLower(c.Name), q):
		return false
	}
	return true
}

func sortCategories(cs []Category) {
	sort.Slice(cs, func(i, j int) bool {
		a, b := cs[i], cs[j]
		if a.Kind == KindClass && b.Kind == KindClass && a.ClassNumber != b.ClassNumber {
			return a.ClassNumber < b.ClassNumber
		}
		if a.Order != b.Order {
			return a.Order < b.Order
		}
		if a.NameKey != b.NameKey {
			return a.NameKey < b.NameKey
		}
		return a.ID < b.ID
	})
}

func (s *Memory) Update(_ context.Context, c Category) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	old, ok := s.m[c.ID]
	if !ok || old.Owner != c.Owner {
		return ErrNotFound
	}
	if old.Version != c.Version-1 {
		return ErrConflict
	}
	for _, o := range s.m {
		if o.ID != c.ID && o.Owner == c.Owner && o.Kind == c.Kind && o.ParentID == c.ParentID && o.NameKey == c.NameKey {
			return ErrDuplicate
		}
	}
	s.m[c.ID] = c
	return nil
}

func (s *Memory) Delete(_ context.Context, owner, id string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	c, ok := s.m[id]
	if !ok || c.Owner != owner {
		return ErrNotFound
	}
	delete(s.m, id)
	return nil
}

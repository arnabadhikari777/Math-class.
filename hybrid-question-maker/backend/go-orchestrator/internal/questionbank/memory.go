package questionbank

import (
	"context"
	"sort"
	"strings"
	"sync"
	"time"
)

// Memory is the in-process store used by tests and by local runs without MongoDB.
type Memory struct {
	mu   sync.Mutex
	sets map[string]Set
	qs   map[string]Question
}

func NewMemory() *Memory { return &Memory{sets: map[string]Set{}, qs: map[string]Question{}} }

func (m *Memory) Ping(context.Context) error { return nil }

func (m *Memory) CreateSet(_ context.Context, s Set) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.sets[s.ID] = s
	return nil
}

func (m *Memory) GetSet(_ context.Context, owner, id string) (Set, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	s, ok := m.sets[id]
	if !ok || s.Owner != owner {
		return Set{}, ErrNotFound
	}
	return s, nil
}

func (m *Memory) ListSets(_ context.Context, owner string, limit int) ([]Set, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Set
	for _, s := range m.sets {
		if s.Owner == owner {
			out = append(out, s)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].CreatedAt.After(out[j].CreatedAt) })
	if limit > 0 && len(out) > limit {
		out = out[:limit]
	}
	return out, nil
}

func (m *Memory) UpdateSet(_ context.Context, owner, id string, name *string, counts *Counts, status *string, ev *Event) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	s, ok := m.sets[id]
	if !ok || s.Owner != owner {
		return ErrNotFound
	}
	if name != nil {
		s.Name = *name
	}
	if counts != nil {
		s.Counts = *counts
	}
	if status != nil {
		s.Status = *status
	}
	if ev != nil {
		s.History = append(s.History, *ev)
	}
	s.UpdatedAt = time.Now().UTC()
	m.sets[id] = s
	return nil
}

func (m *Memory) SetChunks(_ context.Context, owner, id string, chunks []ChunkRecord) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	s, ok := m.sets[id]
	if !ok || s.Owner != owner {
		return ErrNotFound
	}
	s.Chunks = append([]ChunkRecord(nil), chunks...)
	s.UpdatedAt = time.Now().UTC()
	m.sets[id] = s
	return nil
}

func (m *Memory) DeleteSet(_ context.Context, owner, id string) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	s, ok := m.sets[id]
	if !ok || s.Owner != owner {
		return 0, ErrNotFound
	}
	delete(m.sets, id)
	n := 0
	for k, q := range m.qs {
		if q.SetID == id && q.Owner == owner {
			delete(m.qs, k)
			n++
		}
	}
	return n, nil
}

func (m *Memory) hasKey(owner, key, except string) (string, bool) {
	for _, q := range m.qs {
		if q.Owner == owner && q.ContentKey == key && q.ID != except {
			return q.ID, true
		}
	}
	return "", false
}

func (m *Memory) InsertQuestions(_ context.Context, qs []Question) (int, []string, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	n := 0
	var dups []string
	for _, q := range qs {
		if q.ContentKey != "" {
			if _, dup := m.hasKey(q.Owner, q.ContentKey, ""); dup {
				dups = append(dups, q.ID)
				continue
			}
		}
		m.qs[q.ID] = q
		n++
	}
	return n, dups, nil
}

func (m *Memory) AddSeen(_ context.Context, owner, contentKey string, sn Seen) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	for id, q := range m.qs {
		if q.Owner != owner || q.ContentKey != contentKey {
			continue
		}
		for _, e := range q.AlsoFoundIn {
			if e.JobID == sn.JobID && samePtrS(e.FileName, sn.FileName) && samePtrI(e.PageNumber, sn.PageNumber) {
				return nil
			}
		}
		q.AlsoFoundIn = append(q.AlsoFoundIn, sn)
		m.qs[id] = q
		return nil
	}
	return nil
}

func samePtrS(a, b *string) bool { return (a == nil && b == nil) || (a != nil && b != nil && *a == *b) }
func samePtrI(a, b *int) bool    { return (a == nil && b == nil) || (a != nil && b != nil && *a == *b) }

func (m *Memory) GetQuestion(_ context.Context, owner, id string) (Question, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	q, ok := m.qs[id]
	if !ok || q.Owner != owner {
		return Question{}, ErrNotFound
	}
	return q, nil
}

func (m *Memory) GetQuestions(_ context.Context, owner string, ids []string) ([]Question, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Question
	for _, id := range ids {
		if q, ok := m.qs[id]; ok && q.Owner == owner {
			out = append(out, q)
		}
	}
	return out, nil
}

func match(q Question, f Filter) bool {
	b := func(p *bool, v bool) bool { return p == nil || *p == v }
	if f.SetID != "" && q.SetID != f.SetID || f.JobID != "" && q.JobID != f.JobID || f.Status != "" && q.ValidationStatus != f.Status {
		return false
	}
	if !b(f.RequiresImage, q.RequiresImage) || !b(f.HasImage, q.TeacherImage != nil) || !b(f.Saved, q.Saved) {
		return false
	}
	str := func(p *string) string {
		if p == nil {
			return ""
		}
		return *p
	}
	if f.Subject != "" && !strings.EqualFold(str(q.Subject), f.Subject) || f.Topic != "" && !strings.EqualFold(str(q.Topic), f.Topic) ||
		f.Difficulty != "" && q.Difficulty != f.Difficulty || f.Language != "" && q.Language != f.Language {
		return false
	}
	if f.Q != "" {
		needle := strings.ToLower(f.Q)
		hay := strings.ToLower(q.QuestionText + " " + str(q.Topic) + " " + str(q.Subject) + " " + strings.Join(optionValues(q.Options), " "))
		if !strings.Contains(hay, needle) {
			return false
		}
	}
	return true
}

func optionValues(o map[string]string) []string {
	return []string{o["A"], o["B"], o["C"], o["D"]}
}

func (m *Memory) ListQuestions(_ context.Context, owner string, f Filter) ([]Question, int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var all []Question
	for _, q := range m.qs {
		if q.Owner == owner && match(q, f) {
			all = append(all, q)
		}
	}
	sort.Slice(all, func(i, j int) bool {
		if !all[i].CreatedAt.Equal(all[j].CreatedAt) {
			return all[i].CreatedAt.After(all[j].CreatedAt)
		}
		return all[i].ID < all[j].ID
	})
	total := len(all)
	if f.Skip > 0 {
		if f.Skip >= len(all) {
			all = nil
		} else {
			all = all[f.Skip:]
		}
	}
	if f.Limit > 0 && len(all) > f.Limit {
		all = all[:f.Limit]
	}
	return all, total, nil
}

func (m *Memory) ReplaceQuestion(_ context.Context, q Question) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	cur, ok := m.qs[q.ID]
	if !ok || cur.Owner != q.Owner {
		return ErrNotFound
	}
	if cur.Version != q.Version-1 {
		return ErrConflict
	}
	if q.ContentKey != "" {
		if _, dup := m.hasKey(q.Owner, q.ContentKey, q.ID); dup {
			return ErrDuplicate
		}
	}
	m.qs[q.ID] = q
	return nil
}

func (m *Memory) DeleteQuestions(_ context.Context, owner string, ids []string) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	n := 0
	for _, id := range ids {
		if q, ok := m.qs[id]; ok && q.Owner == owner {
			delete(m.qs, id)
			n++
		}
	}
	return n, nil
}

package genbank

import (
	"context"
	"sort"
	"strings"
	"sync"
	"time"

	"hybridquestionmaker/orchestrator/internal/curriculum"
)

// Memory is the in-process store (development mode and tests). It implements Store and curriculum.QuestionRefs.
type Memory struct {
	mu       sync.Mutex
	qs       map[string]Question
	sets     map[string]Set
	jobs     map[string]Job
	attempts map[string]Attempt
}

func NewMemory() *Memory {
	return &Memory{qs: map[string]Question{}, sets: map[string]Set{}, jobs: map[string]Job{}, attempts: map[string]Attempt{}}
}

func (m *Memory) Ping(context.Context) error { return nil }

func (m *Memory) InsertQuestion(_ context.Context, q Question) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, o := range m.qs {
		if o.Owner == q.Owner && o.TextKey == q.TextKey {
			return ErrDuplicate
		}
	}
	m.qs[q.ID] = q
	return nil
}

func (m *Memory) GetQuestion(_ context.Context, owner, id string) (Question, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	q, ok := m.qs[id]
	if !ok || q.Owner != owner {
		return Question{}, ErrNotFound
	}
	return q, nil
}

func (f QFilter) matches(q Question) bool {
	switch {
	case f.SetID != "" && q.SetID != f.SetID,
		f.ClassID != "" && q.ClassID != f.ClassID,
		f.SubjectID != "" && q.SubjectID != f.SubjectID,
		f.ChapterID != "" && q.ChapterID != f.ChapterID,
		f.TopicID != "" && q.TopicID != f.TopicID,
		f.Difficulty != 0 && q.Difficulty != f.Difficulty,
		f.VerificationStatus != "" && q.VerificationStatus != f.VerificationStatus,
		f.ReviewStatus != "" && q.ReviewStatus != f.ReviewStatus,
		!f.CreatedFrom.IsZero() && q.CreatedAt.Before(f.CreatedFrom),
		!f.CreatedTo.IsZero() && !q.CreatedAt.Before(f.CreatedTo):
		return false
	}
	if t := strings.ToLower(strings.TrimSpace(f.Text)); t != "" && !strings.Contains(strings.ToLower(q.QuestionText), t) {
		return false
	}
	return true
}

func page[T any](all []T, skip, limit int) []T {
	if skip < 0 {
		skip = 0
	}
	if limit <= 0 || limit > 500 {
		limit = 500
	}
	if skip >= len(all) {
		return []T{}
	}
	end := skip + limit
	if end > len(all) {
		end = len(all)
	}
	return all[skip:end]
}

func (m *Memory) SearchQuestions(_ context.Context, owner string, f QFilter) ([]Question, int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Question
	for _, q := range m.qs {
		if q.Owner == owner && f.matches(q) {
			out = append(out, q)
		}
	}
	sort.Slice(out, func(i, j int) bool {
		if f.InSetOrder {
			return out[i].Number < out[j].Number
		}
		if !out[i].CreatedAt.Equal(out[j].CreatedAt) {
			return out[i].CreatedAt.After(out[j].CreatedAt)
		}
		return out[i].ID < out[j].ID
	})
	return page(out, f.Skip, f.Limit), len(out), nil
}

func (m *Memory) UpdateQuestion(_ context.Context, q Question) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	o, ok := m.qs[q.ID]
	if !ok || o.Owner != q.Owner {
		return ErrNotFound
	}
	if o.Version != q.Version-1 {
		return ErrConflict
	}
	m.qs[q.ID] = q
	return nil
}

func (m *Memory) DeleteSetQuestions(_ context.Context, owner, setID string) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	n := 0
	for id, q := range m.qs {
		if q.Owner == owner && q.SetID == setID {
			delete(m.qs, id)
			n++
		}
	}
	return n, nil
}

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

func (f SFilter) matches(s Set) bool {
	switch {
	case f.ClassID != "" && s.ClassID != f.ClassID,
		f.SubjectID != "" && s.SubjectID != f.SubjectID,
		f.ChapterID != "" && s.ChapterID != f.ChapterID,
		f.TopicID != "" && s.TopicID != f.TopicID,
		f.Difficulty != 0 && s.Difficulty != f.Difficulty,
		f.SavedOnly && !s.Saved,
		!f.CreatedFrom.IsZero() && s.CreatedAt.Before(f.CreatedFrom),
		!f.CreatedTo.IsZero() && !s.CreatedAt.Before(f.CreatedTo):
		return false
	}
	return true
}

func (m *Memory) ListSets(_ context.Context, owner string, f SFilter) ([]Set, int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Set
	for _, s := range m.sets {
		if s.Owner == owner && f.matches(s) {
			out = append(out, s)
		}
	}
	sort.Slice(out, func(i, j int) bool {
		if !out[i].CreatedAt.Equal(out[j].CreatedAt) {
			return out[i].CreatedAt.After(out[j].CreatedAt)
		}
		return out[i].ID < out[j].ID
	})
	return page(out, f.Skip, f.Limit), len(out), nil
}

func (m *Memory) UpdateSet(_ context.Context, s Set) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	o, ok := m.sets[s.ID]
	if !ok || o.Owner != s.Owner {
		return ErrNotFound
	}
	if o.Version != s.Version-1 {
		return ErrConflict
	}
	m.sets[s.ID] = s
	return nil
}

func (m *Memory) DeleteSet(_ context.Context, owner, id string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	s, ok := m.sets[id]
	if !ok || s.Owner != owner {
		return ErrNotFound
	}
	delete(m.sets, id)
	return nil
}

func (m *Memory) CreateJob(_ context.Context, j Job) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, o := range m.jobs {
		if o.Owner == j.Owner && o.RequestID == j.RequestID && j.RequestID != "" {
			return ErrDuplicate
		}
	}
	m.jobs[j.ID] = j
	return nil
}

func (m *Memory) GetJob(_ context.Context, owner, id string) (Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	j, ok := m.jobs[id]
	if !ok || j.Owner != owner {
		return Job{}, ErrNotFound
	}
	return j, nil
}

func (m *Memory) UpdateJob(_ context.Context, j Job) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	o, ok := m.jobs[j.ID]
	if !ok || o.Owner != j.Owner {
		return ErrNotFound
	}
	m.jobs[j.ID] = j
	return nil
}

func (m *Memory) ListJobs(_ context.Context, owner string, limit int) ([]Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Job
	for _, j := range m.jobs {
		if j.Owner == owner {
			out = append(out, j)
		}
	}
	sort.Slice(out, func(i, k int) bool { return out[i].CreatedAt.After(out[k].CreatedAt) })
	if limit > 0 && len(out) > limit {
		out = out[:limit]
	}
	return out, nil
}

func (m *Memory) FindJobByRequest(_ context.Context, owner, requestID string) (Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, j := range m.jobs {
		if j.Owner == owner && j.RequestID == requestID {
			return j, nil
		}
	}
	return Job{}, ErrNotFound
}

func (m *Memory) ActiveJob(_ context.Context, owner string) (Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	for _, j := range m.jobs {
		if j.Owner == owner && j.Active() {
			return j, nil
		}
	}
	return Job{}, ErrNotFound
}

func (m *Memory) ListActiveJobs(_ context.Context) ([]Job, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Job
	for _, j := range m.jobs {
		if j.Active() {
			out = append(out, j)
		}
	}
	return out, nil
}

func (m *Memory) InterruptActiveJobs(_ context.Context, at time.Time) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	n := 0
	for id, j := range m.jobs {
		if j.Active() {
			j.Status, j.Message, j.UpdatedAt, j.FinishedAt = JobFailed, "The server restarted while this job was running.", at, &at
			m.jobs[id] = j
			n++
		}
	}
	return n, nil
}

func (m *Memory) CreateAttempt(_ context.Context, a Attempt) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.attempts[a.ID] = a
	return nil
}

func (m *Memory) GetAttempt(_ context.Context, owner, id string) (Attempt, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	a, ok := m.attempts[id]
	if !ok || a.Owner != owner {
		return Attempt{}, ErrNotFound
	}
	return a, nil
}

func (m *Memory) UpdateAttempt(_ context.Context, a Attempt) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	o, ok := m.attempts[a.ID]
	if !ok || o.Owner != a.Owner {
		return ErrNotFound
	}
	if o.Version != a.Version-1 {
		return ErrConflict
	}
	m.attempts[a.ID] = a
	return nil
}

func (m *Memory) ListAttempts(_ context.Context, owner, setID string, limit int) ([]Attempt, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	var out []Attempt
	for _, a := range m.attempts {
		if a.Owner == owner && (setID == "" || a.SetID == setID) {
			out = append(out, a)
		}
	}
	sort.Slice(out, func(i, k int) bool { return out[i].StartedAt.After(out[k].StartedAt) })
	if limit > 0 && len(out) > limit {
		out = out[:limit]
	}
	return out, nil
}

// ---- curriculum.QuestionRefs -----------------------------------------------------------------------------------------

func refOf(q Question, kind curriculum.Kind) string {
	switch kind {
	case curriculum.KindClass:
		return q.ClassID
	case curriculum.KindSubject:
		return q.SubjectID
	case curriculum.KindChapter:
		return q.ChapterID
	case curriculum.KindTopic:
		return q.TopicID
	}
	return ""
}

func (m *Memory) CountsBy(_ context.Context, owner string, kind curriculum.Kind) (map[string]int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	out := map[string]int{}
	for _, q := range m.qs {
		if q.Owner == owner {
			if id := refOf(q, kind); id != "" {
				out[id]++
			}
		}
	}
	return out, nil
}

func (m *Memory) CountIn(_ context.Context, owner string, kind curriculum.Kind, id string) (int, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	n := 0
	for _, q := range m.qs {
		if q.Owner == owner && refOf(q, kind) == id {
			n++
		}
	}
	return n, nil
}

func (m *Memory) Reassign(_ context.Context, owner string, kind curriculum.Kind, id string, anc curriculum.Ancestors) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	now := time.Now().UTC()
	for qid, q := range m.qs {
		if q.Owner != owner || refOf(q, kind) != id {
			continue
		}
		q.ClassID = anc.ClassID
		if kind != curriculum.KindClass {
			if anc.SubjectID != "" {
				q.SubjectID = anc.SubjectID
			}
			if anc.ChapterID != "" {
				q.ChapterID = anc.ChapterID
			}
		}
		q.UpdatedAt = now
		m.qs[qid] = q
	}
	for sid, s := range m.sets {
		if s.Owner != owner {
			continue
		}
		hit := (kind == curriculum.KindSubject && s.SubjectID == id) || (kind == curriculum.KindChapter && s.ChapterID == id) || (kind == curriculum.KindTopic && s.TopicID == id)
		if hit {
			s.ClassID = anc.ClassID
			if anc.SubjectID != "" {
				s.SubjectID = anc.SubjectID
			}
			if anc.ChapterID != "" {
				s.ChapterID = anc.ChapterID
			}
			s.UpdatedAt = now
			m.sets[sid] = s
		}
	}
	return nil
}

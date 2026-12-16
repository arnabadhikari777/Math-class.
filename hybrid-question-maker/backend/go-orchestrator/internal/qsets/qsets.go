// Package qsets is the teacher-facing layer over generated questions: Question Sets (list, open, rename, save, delete),
// the teacher's review of answers, the answer key, category-wise search, and the test mode (attempts).
//
// Test mode never exposes an answer key: the views built here for a running attempt contain only the question text and the
// four options. Correct answers appear in an attempt only after it has been submitted, and the score is always computed on the
// server from the stored key.
package qsets

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"sort"
	"strings"
	"time"

	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/timeutil"
)

var (
	ErrInvalid   = errors.New("invalid request")
	ErrSubmitted = errors.New("the test has already been submitted")
	ErrEmptySet  = errors.New("the set has no usable questions")
	ErrBusySet   = errors.New("the set is still being generated")
)

type Service struct {
	Store genbank.Store
	Cat   *curriculum.Service
	Now   func() time.Time
}

func New(st genbank.Store, cat *curriculum.Service) *Service {
	return &Service{Store: st, Cat: cat, Now: timeutil.NowUTC}
}

func newID(prefix string) string {
	b := make([]byte, 10)
	_, _ = rand.Read(b)
	return prefix + hex.EncodeToString(b)
}

// ---- views --------------------------------------------------------------------------------------------------------

// SetView is a set with the CURRENT names of its categories.
type SetView struct {
	genbank.Set
	Labels curriculum.Labels `json:"category"`
}

func (s *Service) setView(ctx context.Context, owner string, set genbank.Set) SetView {
	return SetView{Set: set, Labels: s.Cat.Describe(ctx, owner, set.ClassID, set.SubjectID, set.ChapterID, set.TopicID)}
}

// QuestionView is a question for the TEACHER (it contains the answer and the verification evidence).
type QuestionView struct {
	genbank.Question
	Options  map[string]string `json:"options"`
	Key      string            `json:"answer_key"`
	KeyBasis string            `json:"answer_key_basis"`
	Labels   curriculum.Labels `json:"category"`
}

func (s *Service) questionView(ctx context.Context, owner string, q genbank.Question, cache map[string]curriculum.Labels) QuestionView {
	ck := q.ClassID + "|" + q.SubjectID + "|" + q.ChapterID + "|" + q.TopicID
	l, ok := cache[ck]
	if !ok {
		l = s.Cat.Describe(ctx, owner, q.ClassID, q.SubjectID, q.ChapterID, q.TopicID)
		cache[ck] = l
	}
	return QuestionView{Question: q, Options: q.Options(), Key: q.Key(), KeyBasis: q.KeyBasis(), Labels: l}
}

// ---- sets ---------------------------------------------------------------------------------------------------------

type SetList struct {
	Sets  []SetView `json:"sets"`
	Total int       `json:"total"`
	Limit int       `json:"limit"`
	Skip  int       `json:"skip"`
}

func (s *Service) ListSets(ctx context.Context, owner string, f genbank.SFilter) (SetList, error) {
	if f.Limit <= 0 || f.Limit > 100 {
		f.Limit = 20
	}
	sets, total, err := s.Store.ListSets(ctx, owner, f)
	if err != nil {
		return SetList{}, err
	}
	out := SetList{Sets: make([]SetView, 0, len(sets)), Total: total, Limit: f.Limit, Skip: f.Skip}
	for _, st := range sets {
		out.Sets = append(out.Sets, s.setView(ctx, owner, st))
	}
	return out, nil
}

type SetDetail struct {
	SetView
	Questions []QuestionView `json:"questions"`
}

// GetSet returns a set with its questions in order (teacher view, with answers).
func (s *Service) GetSet(ctx context.Context, owner, id string) (SetDetail, error) {
	set, err := s.Store.GetSet(ctx, owner, id)
	if err != nil {
		return SetDetail{}, err
	}
	qs, _, err := s.Store.SearchQuestions(ctx, owner, genbank.QFilter{SetID: id, InSetOrder: true, Limit: 500})
	if err != nil {
		return SetDetail{}, err
	}
	cache := map[string]curriculum.Labels{}
	d := SetDetail{SetView: s.setView(ctx, owner, set), Questions: make([]QuestionView, 0, len(qs))}
	for _, q := range qs {
		d.Questions = append(d.Questions, s.questionView(ctx, owner, q, cache))
	}
	return d, nil
}

// UpdateSet renames a set and/or marks it saved ("keep for later").
func (s *Service) UpdateSet(ctx context.Context, owner, id string, title *string, saved *bool) (SetView, error) {
	set, err := s.Store.GetSet(ctx, owner, id)
	if err != nil {
		return SetView{}, err
	}
	if title != nil {
		t := strings.Join(strings.Fields(*title), " ")
		if t == "" || len([]rune(t)) > 200 {
			return SetView{}, fmt.Errorf("%w: the title must be 1 to 200 characters", ErrInvalid)
		}
		set.Title = t
	}
	if saved != nil {
		set.Saved = *saved
	}
	set.UpdatedAt, set.Version = s.Now(), set.Version+1
	if err := s.Store.UpdateSet(ctx, set); err != nil {
		return SetView{}, err
	}
	return s.setView(ctx, owner, set), nil
}

// DeleteSet deletes a set together with its questions. The caller must have confirmed (the API requires confirm=true).
func (s *Service) DeleteSet(ctx context.Context, owner, id string) (int, error) {
	if _, err := s.Store.GetSet(ctx, owner, id); err != nil {
		return 0, err
	}
	n, err := s.Store.DeleteSetQuestions(ctx, owner, id)
	if err != nil {
		return 0, err
	}
	return n, s.Store.DeleteSet(ctx, owner, id)
}

// ---- question search ----------------------------------------------------------------------------------------------

type QuestionList struct {
	Questions []QuestionView `json:"questions"`
	Total     int            `json:"total"`
	Limit     int            `json:"limit"`
	Skip      int            `json:"skip"`
}

// SearchQuestions finds questions by class, subject, chapter, topic, difficulty, creation date and verification status. Every
// filter works together with the others and every one compares stable ids (or exact values), never names.
func (s *Service) SearchQuestions(ctx context.Context, owner string, f genbank.QFilter) (QuestionList, error) {
	if f.Limit <= 0 || f.Limit > 100 {
		f.Limit = 20
	}
	if f.Skip < 0 {
		f.Skip = 0
	}
	qs, total, err := s.Store.SearchQuestions(ctx, owner, f)
	if err != nil {
		return QuestionList{}, err
	}
	cache := map[string]curriculum.Labels{}
	out := QuestionList{Questions: make([]QuestionView, 0, len(qs)), Total: total, Limit: f.Limit, Skip: f.Skip}
	for _, q := range qs {
		out.Questions = append(out.Questions, s.questionView(ctx, owner, q, cache))
	}
	return out, nil
}

// ---- review -------------------------------------------------------------------------------------------------------

// Review applies a teacher decision to one question. Every change of the answer key is recorded in answer_history; nothing is
// replaced silently.
//
//	approve     accept the current answer key (the proposed answer becomes the final answer)
//	set_answer  choose the correct option yourself (A-D)
//	reject      leave the question out of tests
//	reset       back to pending (the final answer set by a teacher stays in the history)
func (s *Service) Review(ctx context.Context, owner, questionID, action, answer string) (QuestionView, error) {
	q, err := s.Store.GetQuestion(ctx, owner, questionID)
	if err != nil {
		return QuestionView{}, err
	}
	now := s.Now()
	switch action {
	case "approve":
		if q.FinalVerifiedAnswer == "" {
			q.AnswerHistory = append(q.AnswerHistory, genbank.AnswerChange{At: now, From: "", To: q.ProposedAnswer, By: "teacher", Reason: "Teacher accepted the proposed answer"})
			q.FinalVerifiedAnswer = q.ProposedAnswer
		}
		q.ReviewStatus = genbank.ReviewApproved
	case "set_answer":
		if len(answer) != 1 || !strings.Contains("ABCD", answer) {
			return QuestionView{}, fmt.Errorf("%w: the answer must be A, B, C or D", ErrInvalid)
		}
		if answer != q.Key() || q.FinalVerifiedAnswer == "" {
			q.AnswerHistory = append(q.AnswerHistory, genbank.AnswerChange{At: now, From: q.Key(), To: answer, By: "teacher", Reason: "Teacher chose the correct option"})
		}
		q.FinalVerifiedAnswer = answer
		q.ReviewStatus = genbank.ReviewApproved
	case "reject":
		q.ReviewStatus = genbank.ReviewRejected
	case "reset":
		q.ReviewStatus = genbank.ReviewPending
	default:
		return QuestionView{}, fmt.Errorf("%w: unknown action", ErrInvalid)
	}
	q.UpdatedAt, q.Version = now, q.Version+1
	if err := s.Store.UpdateQuestion(ctx, q); err != nil {
		return QuestionView{}, err
	}
	if err := s.refreshSet(ctx, owner, q.SetID); err != nil {
		return QuestionView{}, err
	}
	return s.questionView(ctx, owner, q, map[string]curriculum.Labels{}), nil
}

func (s *Service) refreshSet(ctx context.Context, owner, setID string) error {
	set, err := s.Store.GetSet(ctx, owner, setID)
	if err != nil {
		return err
	}
	c, err := generation.Recount(ctx, s.Store, owner, setID)
	if err != nil {
		return err
	}
	set.Counts, set.UpdatedAt, set.Version = c, s.Now(), set.Version+1
	return s.Store.UpdateSet(ctx, set)
}

// ---- tests (attempts) ---------------------------------------------------------------------------------------------

// TestQuestion is what a test taker sees: no answer, no explanation, no verification data.
type TestQuestion struct {
	ID      string            `json:"id"`
	Number  int               `json:"number"`
	Text    string            `json:"question_text"`
	Options map[string]string `json:"options"`
}

// ResultLine is one graded question (only present after submission).
type ResultLine struct {
	QuestionID  string `json:"question_id"`
	Number      int    `json:"number"`
	Chosen      string `json:"chosen"`
	Correct     string `json:"correct"`
	IsCorrect   bool   `json:"is_correct"`
	Explanation string `json:"explanation"`
	KeyBasis    string `json:"answer_key_basis"`
}

type Result struct {
	Total      int          `json:"total"`
	Correct    int          `json:"correct"`
	Wrong      int          `json:"wrong"`
	Unanswered int          `json:"unanswered"`
	Percent    float64      `json:"percent"`
	Lines      []ResultLine `json:"lines"`
}

type AttemptView struct {
	ID          string            `json:"id"`
	SetID       string            `json:"set_id"`
	SetTitle    string            `json:"set_title"`
	Status      string            `json:"status"`
	StartedAt   time.Time         `json:"started_at"`
	SubmittedAt *time.Time        `json:"submitted_at"`
	Total       int               `json:"total"`
	Answered    int               `json:"answered"`
	Unanswered  []int             `json:"unanswered_numbers"`
	Answers     map[string]string `json:"answers"`
	Questions   []TestQuestion    `json:"questions"`
	Result      *Result           `json:"result,omitempty"` // only after submission
}

// StartTest creates an attempt over the set's usable questions (rejected questions are left out), in set order.
func (s *Service) StartTest(ctx context.Context, owner, setID string) (AttemptView, error) {
	set, err := s.Store.GetSet(ctx, owner, setID)
	if err != nil {
		return AttemptView{}, err
	}
	if set.Status == genbank.SetGenerating {
		return AttemptView{}, ErrBusySet
	}
	qs, _, err := s.Store.SearchQuestions(ctx, owner, genbank.QFilter{SetID: setID, InSetOrder: true, Limit: 500})
	if err != nil {
		return AttemptView{}, err
	}
	var ids []string
	for _, q := range qs {
		if q.ReviewStatus != genbank.ReviewRejected {
			ids = append(ids, q.ID)
		}
	}
	if len(ids) == 0 {
		return AttemptView{}, ErrEmptySet
	}
	now := s.Now()
	a := genbank.Attempt{ID: newID("at-"), Owner: owner, SetID: setID, Status: "in_progress", QuestionIDs: ids, Answers: map[string]string{}, Total: len(ids),
		Version: 1, StartedAt: now, UpdatedAt: now}
	if err := s.Store.CreateAttempt(ctx, a); err != nil {
		return AttemptView{}, err
	}
	return s.attemptView(ctx, owner, a, set.Title)
}

func (s *Service) GetAttempt(ctx context.Context, owner, id string) (AttemptView, error) {
	a, err := s.Store.GetAttempt(ctx, owner, id)
	if err != nil {
		return AttemptView{}, err
	}
	title := ""
	if set, err := s.Store.GetSet(ctx, owner, a.SetID); err == nil {
		title = set.Title
	}
	return s.attemptView(ctx, owner, a, title)
}

// SaveAnswer records (or clears, with option "") one answer. One option per question; answers are refused after submission.
func (s *Service) SaveAnswer(ctx context.Context, owner, attemptID, questionID, option string) (AttemptView, error) {
	a, err := s.Store.GetAttempt(ctx, owner, attemptID)
	if err != nil {
		return AttemptView{}, err
	}
	if a.Status != "in_progress" {
		return AttemptView{}, ErrSubmitted
	}
	if !contains(a.QuestionIDs, questionID) {
		return AttemptView{}, fmt.Errorf("%w: the question is not part of this test", ErrInvalid)
	}
	if option != "" && (len(option) != 1 || !strings.Contains("ABCD", option)) {
		return AttemptView{}, fmt.Errorf("%w: choose A, B, C or D", ErrInvalid)
	}
	if a.Answers == nil {
		a.Answers = map[string]string{}
	}
	if option == "" {
		delete(a.Answers, questionID)
	} else {
		a.Answers[questionID] = option
	}
	a.UpdatedAt, a.Version = s.Now(), a.Version+1
	if err := s.Store.UpdateAttempt(ctx, a); err != nil {
		return AttemptView{}, err
	}
	return s.attemptView(ctx, owner, a, "")
}

// Submit grades the attempt on the server from the stored answer key and stores the result (with the key as it was at that time).
func (s *Service) Submit(ctx context.Context, owner, attemptID string) (AttemptView, error) {
	a, err := s.Store.GetAttempt(ctx, owner, attemptID)
	if err != nil {
		return AttemptView{}, err
	}
	if a.Status != "in_progress" {
		return AttemptView{}, ErrSubmitted
	}
	byID, err := s.questionsByID(ctx, owner, a.SetID)
	if err != nil {
		return AttemptView{}, err
	}
	now := s.Now()
	a.Results, a.Correct, a.Wrong, a.Unanswered = nil, 0, 0, 0
	for _, id := range a.QuestionIDs {
		q, ok := byID[id]
		if !ok {
			continue
		}
		chosen := a.Answers[id]
		r := genbank.AttemptResult{QuestionID: id, Number: q.Number, Chosen: chosen, Correct: q.Key(), KeyBasis: q.KeyBasis()}
		switch {
		case chosen == "":
			a.Unanswered++
		case chosen == q.Key():
			r.IsCorrect = true
			a.Correct++
		default:
			a.Wrong++
		}
		a.Results = append(a.Results, r)
	}
	a.Total = len(a.Results)
	a.Status, a.SubmittedAt, a.UpdatedAt, a.Version = "submitted", &now, now, a.Version+1
	if err := s.Store.UpdateAttempt(ctx, a); err != nil {
		return AttemptView{}, err
	}
	title := ""
	if set, err := s.Store.GetSet(ctx, owner, a.SetID); err == nil {
		title = set.Title
	}
	return s.attemptView(ctx, owner, a, title)
}

// ListAttempts returns the attempts of a set (newest first), without questions.
func (s *Service) ListAttempts(ctx context.Context, owner, setID string) ([]genbank.Attempt, error) {
	as, err := s.Store.ListAttempts(ctx, owner, setID, 50)
	for i := range as { // the list never carries answers of an unfinished attempt's key
		if as[i].Status != "submitted" {
			as[i].Results = nil
		}
	}
	return as, err
}

func (s *Service) questionsByID(ctx context.Context, owner, setID string) (map[string]genbank.Question, error) {
	qs, _, err := s.Store.SearchQuestions(ctx, owner, genbank.QFilter{SetID: setID, InSetOrder: true, Limit: 500})
	if err != nil {
		return nil, err
	}
	m := make(map[string]genbank.Question, len(qs))
	for _, q := range qs {
		m[q.ID] = q
	}
	return m, nil
}

func (s *Service) attemptView(ctx context.Context, owner string, a genbank.Attempt, title string) (AttemptView, error) {
	byID, err := s.questionsByID(ctx, owner, a.SetID)
	if err != nil {
		return AttemptView{}, err
	}
	v := AttemptView{ID: a.ID, SetID: a.SetID, SetTitle: title, Status: a.Status, StartedAt: a.StartedAt, SubmittedAt: a.SubmittedAt, Total: len(a.QuestionIDs),
		Answers: map[string]string{}, Unanswered: []int{}, Questions: []TestQuestion{}}
	for i, id := range a.QuestionIDs {
		q, ok := byID[id]
		if !ok {
			continue
		}
		v.Questions = append(v.Questions, TestQuestion{ID: id, Number: i + 1, Text: q.QuestionText, Options: q.Options()})
		if ch, ok := a.Answers[id]; ok {
			v.Answers[id] = ch
			v.Answered++
		} else {
			v.Unanswered = append(v.Unanswered, i+1)
		}
	}
	if a.Status == "submitted" {
		res := &Result{Total: a.Total, Correct: a.Correct, Wrong: a.Wrong, Unanswered: a.Unanswered}
		if a.Total > 0 {
			res.Percent = float64(int(float64(a.Correct)/float64(a.Total)*10000+0.5)) / 100
		}
		for _, r := range a.Results {
			line := ResultLine{QuestionID: r.QuestionID, Number: r.Number, Chosen: r.Chosen, Correct: r.Correct, IsCorrect: r.IsCorrect, KeyBasis: r.KeyBasis}
			if q, ok := byID[r.QuestionID]; ok {
				line.Explanation = q.Explanation
			}
			res.Lines = append(res.Lines, line)
		}
		sort.Slice(res.Lines, func(i, j int) bool { return res.Lines[i].Number < res.Lines[j].Number })
		v.Result = res
	}
	return v, nil
}

func contains(l []string, s string) bool {
	for _, x := range l {
		if x == s {
			return true
		}
	}
	return false
}

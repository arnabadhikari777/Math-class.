package tests

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/qsets"
)

func newSetEnv(t *testing.T, b p2Backend, svc *curriculum.Service, count int) (*genEnv, *qsets.Service, qsets.SetDetail) {
	t.Helper()
	g := newGenEnv(t, b, svc)
	job, err := g.start(t, func(r *generation.Request) { r.Count = count })
	if err != nil {
		t.Fatal(err)
	}
	job = g.finish(t, job.ID)
	qs := qsets.New(b.g, svc)
	d, err := qs.GetSet(testCtx(t), teacher, job.SetID)
	if err != nil || len(d.Questions) != count {
		t.Fatalf("%v %d", err, len(d.Questions))
	}
	return g, qs, d
}

func TestQuestionSetIsOrganisedSavedAndRetrievable(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g, qs, d := newSetEnv(t, b, svc, 4)
		if d.Labels.Class != "Class 5" || d.Labels.Subject != "Mathematics" || d.Labels.Chapter != "Fractions" || d.Labels.Topic != "Proper fractions" || d.Difficulty != 7 || d.Counts.Total != 4 || d.CreatedAt.IsZero() {
			t.Fatalf("%+v", d)
		}
		for i, q := range d.Questions {
			if q.Number != i+1 || q.Options["A"] == "" || q.Options["D"] == "" || q.Key == "" || q.KeyBasis != "verified" || q.Labels.Chapter != "Fractions" {
				t.Fatalf("question %d: %+v", i+1, q)
			}
		}
		// rename the set, keep it for later, list and find it again with category filters
		title, saved := "Fractions practice 1", true
		if _, err := qs.UpdateSet(testCtx(t), teacher, d.ID, &title, &saved); err != nil {
			t.Fatal(err)
		}
		bad := "   "
		if _, err := qs.UpdateSet(testCtx(t), teacher, d.ID, &bad, nil); !errors.Is(err, qsets.ErrInvalid) {
			t.Fatal("empty titles are refused")
		}
		l, _ := qs.ListSets(testCtx(t), teacher, genbank.SFilter{ChapterID: g.tr.Fractions.ID, SavedOnly: true})
		if l.Total != 1 || l.Sets[0].Title != title || !l.Sets[0].Saved {
			t.Fatalf("%+v", l)
		}
		if l, _ := qs.ListSets(testCtx(t), teacher, genbank.SFilter{ChapterID: g.tr.Rivers.ID}); l.Total != 0 || len(l.Sets) != 0 {
			t.Fatal("the filter must exclude other chapters")
		}
		if l, _ := qs.ListSets(testCtx(t), "someone-else", genbank.SFilter{}); l.Total != 0 {
			t.Fatal("another teacher sees no sets")
		}
		if _, err := qs.GetSet(testCtx(t), "someone-else", d.ID); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatal("unauthorised set access")
		}
		// delete removes the set and its questions together
		n, err := qs.DeleteSet(testCtx(t), teacher, d.ID)
		if err != nil || n != 4 {
			t.Fatal(n, err)
		}
		if _, total, _ := b.g.SearchQuestions(testCtx(t), teacher, genbank.QFilter{SetID: d.ID}); total != 0 {
			t.Fatal("questions must go with the set")
		}
	})
}

func TestTeacherReviewRecordsEveryAnswerChange(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		g, qs, d := newSetEnv(t, b, svc, 2)
		// make the first question unverified (as if the engines could not check it)
		q0, _ := b.g.GetQuestion(testCtx(t), teacher, d.Questions[0].ID)
		q0.VerificationStatus, q0.FinalVerifiedAnswer, q0.AnswerHistory, q0.Version = genbank.Unverified, "", nil, q0.Version+1
		if err := b.g.UpdateQuestion(testCtx(t), q0); err != nil {
			t.Fatal(err)
		}
		_ = g
		v, err := qs.Review(testCtx(t), teacher, q0.ID, "approve", "")
		if err != nil || v.FinalVerifiedAnswer != "B" || v.ReviewStatus != genbank.ReviewApproved || len(v.AnswerHistory) != 1 || v.AnswerHistory[0].By != "teacher" || v.KeyBasis != "teacher_confirmed" || v.VerificationStatus != genbank.Unverified {
			t.Fatalf("approving keeps the verification status honest and records who decided: %+v %v", v, err)
		}
		v, err = qs.Review(testCtx(t), teacher, q0.ID, "set_answer", "C")
		if err != nil || v.FinalVerifiedAnswer != "C" || v.Key != "C" || v.ProposedAnswer != "B" || len(v.AnswerHistory) != 2 || v.AnswerHistory[1].From != "B" || v.AnswerHistory[1].To != "C" {
			t.Fatalf("the proposed answer is preserved and the change recorded: %+v %v", v, err)
		}
		for _, bad := range []string{"E", "", "AB", "a"} {
			if _, err := qs.Review(testCtx(t), teacher, q0.ID, "set_answer", bad); !errors.Is(err, qsets.ErrInvalid) {
				t.Errorf("%q must be refused", bad)
			}
		}
		if _, err := qs.Review(testCtx(t), teacher, q0.ID, "explode", ""); !errors.Is(err, qsets.ErrInvalid) {
			t.Fatal("unknown action")
		}
		if _, err := qs.Review(testCtx(t), "someone-else", q0.ID, "approve", ""); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatal("ownership")
		}
		if _, err := qs.Review(testCtx(t), teacher, d.Questions[1].ID, "reject", ""); err != nil {
			t.Fatal(err)
		}
		set, _ := qs.GetSet(testCtx(t), teacher, d.ID)
		if set.Counts.Rejected != 1 || set.Counts.Total != 2 || set.Counts.Unverified != 1 {
			t.Fatalf("set counters follow the reviews: %+v", set.Counts)
		}
	})
}

func TestTestModeHidesAnswersUntilSubmissionAndScoresOnTheServer(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		_, qs, d := newSetEnv(t, b, svc, 4)
		ctx := testCtx(t)
		a, err := qs.StartTest(ctx, teacher, d.ID)
		if err != nil || a.Total != 4 || len(a.Questions) != 4 || a.Status != "in_progress" || len(a.Unanswered) != 4 {
			t.Fatalf("%+v %v", a, err)
		}
		raw, _ := json.Marshal(a)
		for _, secret := range []string{"answer_key", "correct", "explanation", "proposed", "verification", "final_verified", "Because."} {
			if strings.Contains(string(raw), secret) {
				t.Fatalf("test mode leaks %q before submission: %s", secret, raw)
			}
		}
		for i, q := range a.Questions {
			if q.Number != i+1 || len(q.Options) != 4 {
				t.Fatalf("%+v", q)
			}
		}
		ids := make([]string, 4)
		for i, q := range a.Questions {
			ids[i] = q.ID
		}
		// answer 1 correct (B), 2 wrong (A), 3 changed from wrong to correct, 4 left unanswered
		step := func(q, opt string) qsets.AttemptView {
			v, err := qs.SaveAnswer(ctx, teacher, a.ID, q, opt)
			if err != nil {
				t.Fatalf("%s=%s: %v", q, opt, err)
			}
			return v
		}
		step(ids[0], "B")
		step(ids[1], "A")
		step(ids[2], "D")
		v := step(ids[2], "B")
		if v.Answered != 3 || len(v.Unanswered) != 1 || v.Unanswered[0] != 4 || v.Answers[ids[2]] != "B" || v.Result != nil {
			t.Fatalf("one option per question, unanswered questions are shown, no result yet: %+v", v)
		}
		if again, _ := qs.GetAttempt(ctx, teacher, a.ID); again.Result != nil || strings.Contains(mustJSON(again), "answer_key") {
			t.Fatal("reloading a running test must not reveal anything")
		}
		if _, err := qs.SaveAnswer(ctx, teacher, a.ID, ids[0], "E"); !errors.Is(err, qsets.ErrInvalid) {
			t.Fatal("only A-D")
		}
		if _, err := qs.SaveAnswer(ctx, teacher, a.ID, "gq-not-in-test", "A"); !errors.Is(err, qsets.ErrInvalid) {
			t.Fatal("only questions of this test")
		}
		if _, err := qs.SaveAnswer(ctx, "someone-else", a.ID, ids[0], "A"); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatal("ownership")
		}
		cleared := step(ids[1], "") // an answer can be taken back
		if cleared.Answered != 2 {
			t.Fatal("clearing an answer")
		}
		step(ids[1], "A")
		// the teacher changes the key of question 2 to A AFTER the student answered and BEFORE submission: the key at submission counts
		if _, err := qs.Review(ctx, teacher, ids[1], "set_answer", "A"); err != nil {
			t.Fatal(err)
		}
		done, err := qs.Submit(ctx, teacher, a.ID)
		if err != nil || done.Status != "submitted" || done.SubmittedAt == nil || done.Result == nil {
			t.Fatalf("%+v %v", done, err)
		}
		r := done.Result
		if r.Total != 4 || r.Correct != 3 || r.Wrong != 0 || r.Unanswered != 1 || r.Percent != 75 || len(r.Lines) != 4 {
			t.Fatalf("%+v", r)
		}
		for _, l := range r.Lines {
			if l.Correct == "" || l.Explanation == "" {
				t.Fatalf("after submission the correct answers and explanations are shown: %+v", l)
			}
		}
		if r.Lines[3].Chosen != "" || r.Lines[3].IsCorrect {
			t.Fatal("unanswered is not correct")
		}
		if _, err := qs.Submit(ctx, teacher, a.ID); !errors.Is(err, qsets.ErrSubmitted) {
			t.Fatal("a test can be submitted once")
		}
		if _, err := qs.SaveAnswer(ctx, teacher, a.ID, ids[3], "B"); !errors.Is(err, qsets.ErrSubmitted) {
			t.Fatal("no answers after submission")
		}
		// the stored result is a snapshot: a later change of the key does not change a past score
		if _, err := qs.Review(ctx, teacher, ids[0], "set_answer", "D"); err != nil {
			t.Fatal(err)
		}
		again, _ := qs.GetAttempt(ctx, teacher, a.ID)
		if again.Result.Correct != 3 || again.Result.Lines[0].Correct != "B" {
			t.Fatalf("%+v", again.Result)
		}
		list, _ := qs.ListAttempts(ctx, teacher, d.ID)
		if len(list) != 1 || list[0].Status != "submitted" || list[0].SubmittedAt == nil || list[0].SubmittedAt.Before(list[0].StartedAt) {
			t.Fatalf("%+v", list)
		}
		// rejected questions are not part of a new test; an empty set cannot be tested
		for _, id := range ids {
			_, _ = qs.Review(ctx, teacher, id, "reject", "")
		}
		if _, err := qs.StartTest(ctx, teacher, d.ID); !errors.Is(err, qsets.ErrEmptySet) {
			t.Fatalf("want ErrEmptySet, got %v", err)
		}
	})
}

func mustJSON(v any) string { b, _ := json.Marshal(v); return string(b) }

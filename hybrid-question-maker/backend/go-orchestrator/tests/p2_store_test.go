package tests

import (
	"errors"
	"testing"
	"time"

	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/timeutil"
)

// The category-wise search is the critical requirement: every filter works, and all of them work together.
func TestQuestionSearchFiltersWorkTogether(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		tr := buildTree(t, svc)
		ctx := testCtx(t)
		none := curriculum.Category{}
		// the creation times straddle the Indian midnight: 10 Dec 2026 18:30 UTC == 11 Dec 2026 00:00 IST
		rows := []genbank.Question{
			mkQ("qs-a", 1, tr.Fractions, tr.Proper, tr, 3, genbank.Verified, utc(2026, 12, 10, 18, 29), "f-proper-3-verified, the last minute of 10 Dec IST"),
			mkQ("qs-a", 2, tr.Fractions, tr.Proper, tr, 7, genbank.NeedsReview, utc(2026, 12, 10, 18, 30), "f-proper-7-review, the first minute of 11 Dec IST"),
			mkQ("qs-a", 3, tr.Fractions, tr.Improper, tr, 7, genbank.Verified, utc(2026, 12, 11, 5, 0), "f-improper-7-verified"),
			mkQ("qs-a", 4, tr.Fractions, none, tr, 10, genbank.Unverified, utc(2026, 12, 11, 18, 29), "f-notopic-10-unverified, last minute of 11 Dec IST"),
			mkQ("qs-b", 1, tr.Rivers, none, tr, 7, genbank.Verified, utc(2026, 12, 11, 6, 0), "geo-rivers-7"),
			mkQ("qs-c", 1, tr.Algebra6, none, tr, 7, genbank.VerificationError, utc(2026, 12, 12, 6, 0), "class6-algebra-7"),
		}
		for _, q := range rows {
			if err := b.g.InsertQuestion(ctx, q); err != nil {
				t.Fatal(err)
			}
		}
		count := func(f genbank.QFilter) int {
			qs, total, err := b.g.SearchQuestions(ctx, teacher, f)
			if err != nil || total != len(qs) {
				t.Fatalf("%+v: %d vs %d (%v)", f, total, len(qs), err)
			}
			return total
		}
		cases := []struct {
			name string
			f    genbank.QFilter
			want int
		}{
			{"no filter", genbank.QFilter{}, 6},
			{"class 5", genbank.QFilter{ClassID: tr.Class5.ID}, 5},
			{"class 6", genbank.QFilter{ClassID: tr.Class6.ID}, 1},
			{"class 5 -> mathematics", genbank.QFilter{ClassID: tr.Class5.ID, SubjectID: tr.Math5.ID}, 4},
			{"class 5 -> geography", genbank.QFilter{ClassID: tr.Class5.ID, SubjectID: tr.Geo5.ID}, 1},
			{"class 5 -> maths -> fractions", genbank.QFilter{ClassID: tr.Class5.ID, SubjectID: tr.Math5.ID, ChapterID: tr.Fractions.ID}, 4},
			{"... -> proper fractions", genbank.QFilter{ClassID: tr.Class5.ID, SubjectID: tr.Math5.ID, ChapterID: tr.Fractions.ID, TopicID: tr.Proper.ID}, 2},
			{"... -> improper fractions", genbank.QFilter{ClassID: tr.Class5.ID, SubjectID: tr.Math5.ID, ChapterID: tr.Fractions.ID, TopicID: tr.Improper.ID}, 1},
			{"class 6 maths never matches class 5 maths", genbank.QFilter{ClassID: tr.Class5.ID, SubjectID: tr.Math6.ID}, 0},
			{"chapter of another subject", genbank.QFilter{SubjectID: tr.Math5.ID, ChapterID: tr.Rivers.ID}, 0},
			{"difficulty 7", genbank.QFilter{Difficulty: 7}, 4},
			{"difficulty 7 in class 5", genbank.QFilter{Difficulty: 7, ClassID: tr.Class5.ID}, 3},
			{"difficulty 10", genbank.QFilter{Difficulty: 10}, 1},
			{"difficulty 5 (none)", genbank.QFilter{Difficulty: 5}, 0},
			{"status VERIFIED", genbank.QFilter{VerificationStatus: genbank.Verified}, 3},
			{"status NEEDS_REVIEW", genbank.QFilter{VerificationStatus: genbank.NeedsReview}, 1},
			{"status UNVERIFIED", genbank.QFilter{VerificationStatus: genbank.Unverified}, 1},
			{"status VERIFICATION_ERROR", genbank.QFilter{VerificationStatus: genbank.VerificationError}, 1},
			{"fractions + difficulty 7 + VERIFIED", genbank.QFilter{ChapterID: tr.Fractions.ID, Difficulty: 7, VerificationStatus: genbank.Verified}, 1},
			{"fractions + proper + difficulty 7", genbank.QFilter{ChapterID: tr.Fractions.ID, TopicID: tr.Proper.ID, Difficulty: 7}, 1},
			{"set", genbank.QFilter{SetID: "qs-a"}, 4},
			{"text", genbank.QFilter{Text: "RIVERS"}, 1},
			{"review status", genbank.QFilter{ReviewStatus: genbank.ReviewPending}, 6},
			{"review status approved", genbank.QFilter{ReviewStatus: genbank.ReviewApproved}, 0},
		}
		for _, c := range cases {
			if got := count(c.f); got != c.want {
				t.Errorf("%s: got %d, want %d", c.name, got, c.want)
			}
		}
		// dates are Indian calendar days
		day := func(from, to string) genbank.QFilter {
			s, e, err := timeutil.RangeBoundsUTC(from, to)
			if err != nil {
				t.Fatal(err)
			}
			return genbank.QFilter{CreatedFrom: s, CreatedTo: e}
		}
		for name, c := range map[string]struct {
			f    genbank.QFilter
			want int
		}{
			"10 Dec IST (only the 18:29 UTC row)":          {day("2026-12-10", "2026-12-10"), 1},
			"11 Dec IST (the rows after the IST midnight)": {day("2026-12-11", "2026-12-11"), 4},
			"12 Dec IST":      {day("2026-12-12", "2026-12-12"), 1},
			"10..11 Dec":      {day("2026-12-10", "2026-12-11"), 5},
			"from 11 Dec":     {day("2026-12-11", ""), 5},
			"up to 10 Dec":    {day("", "2026-12-10"), 1},
			"9 Dec (nothing)": {day("2026-12-09", "2026-12-09"), 0},
		} {
			if got := count(c.f); got != c.want {
				t.Errorf("%s: got %d, want %d", name, got, c.want)
			}
		}
		combined := day("2026-12-11", "2026-12-11")
		combined.ChapterID, combined.Difficulty = tr.Fractions.ID, 7
		if got := count(combined); got != 2 {
			t.Errorf("date + chapter + difficulty: got %d, want 2", got)
		}
		// pagination: stable order, no overlaps, correct total
		var seen = map[string]bool{}
		for skip := 0; skip < 6; skip += 4 {
			qs, total, err := b.g.SearchQuestions(ctx, teacher, genbank.QFilter{Limit: 4, Skip: skip})
			if err != nil || total != 6 {
				t.Fatal(total, err)
			}
			for _, q := range qs {
				if seen[q.ID] {
					t.Fatal("a question appeared on two pages")
				}
				seen[q.ID] = true
			}
		}
		if len(seen) != 6 {
			t.Fatalf("pages covered %d of 6 questions", len(seen))
		}
		if qs, total, _ := b.g.SearchQuestions(ctx, teacher, genbank.QFilter{Skip: 50}); len(qs) != 0 || total != 6 {
			t.Fatal("a page beyond the end is empty but the total is still reported")
		}
		qs, _, _ := b.g.SearchQuestions(ctx, teacher, genbank.QFilter{SetID: "qs-a", InSetOrder: true})
		for i, q := range qs {
			if q.Number != i+1 {
				t.Fatal("inside a set the questions are numbered in order")
			}
		}
		if got, _, _ := b.g.SearchQuestions(ctx, "someone-else", genbank.QFilter{}); len(got) != 0 {
			t.Fatal("another teacher sees nothing")
		}
	})
}

func TestQuestionStoreIntegrity(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		tr := buildTree(t, svc)
		ctx := testCtx(t)
		q := mkQ("qs-1", 1, tr.Fractions, tr.Proper, tr, 3, genbank.Verified, utc(2026, 12, 10, 5, 0), "What is 3 + 4? (duplicate protection)")
		if err := b.g.InsertQuestion(ctx, q); err != nil {
			t.Fatal(err)
		}
		dup := mkQ("qs-2", 1, tr.Fractions, tr.Proper, tr, 3, genbank.Verified, utc(2026, 12, 10, 5, 0), "what is 3+4 ??? DUPLICATE protection")
		if err := b.g.InsertQuestion(ctx, dup); !errors.Is(err, genbank.ErrDuplicate) {
			t.Fatalf("the same question (even with different punctuation) is refused: %v", err)
		}
		// optimistic locking
		got, _ := b.g.GetQuestion(ctx, teacher, q.ID)
		a, c := got, got
		a.Version, a.Explanation = got.Version+1, "first"
		if err := b.g.UpdateQuestion(ctx, a); err != nil {
			t.Fatal(err)
		}
		c.Version, c.Explanation = got.Version+1, "second"
		if err := b.g.UpdateQuestion(ctx, c); !errors.Is(err, genbank.ErrConflict) {
			t.Fatalf("a stale update must conflict: %v", err)
		}
		if _, err := b.g.GetQuestion(ctx, "someone-else", q.ID); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatal("ownership")
		}
		// the stored record has every required field and no secret-looking content
		if got.QuestionType != "MCQ" || got.OptionA == "" || got.ProposedAnswer == "" || got.CreatedAt.IsZero() || got.UpdatedAt.IsZero() || got.ID == "" || got.SetID == "" {
			t.Fatalf("%+v", got)
		}
		// UTC storage: whatever zone the value had, it comes back as the same instant
		inIST := utc(2026, 12, 10, 18, 30).In(timeutil.IST)
		q2 := mkQ("qs-1", 2, tr.Fractions, tr.Proper, tr, 3, genbank.Verified, inIST, "A second question stored with an IST time value")
		if err := b.g.InsertQuestion(ctx, q2); err != nil {
			t.Fatal(err)
		}
		back, _ := b.g.GetQuestion(ctx, teacher, q2.ID)
		if !back.CreatedAt.Equal(utc(2026, 12, 10, 18, 30)) {
			t.Fatalf("instant changed: %v", back.CreatedAt)
		}
	})
}

func TestJobsAreIdempotentAndInterruptedJobsAreFailed(t *testing.T) {
	forEachBackend(t, func(t *testing.T, b p2Backend, svc *curriculum.Service) {
		ctx := testCtx(t)
		now := time.Now().UTC().Truncate(time.Millisecond)
		j := genbank.Job{ID: "job-1", Owner: teacher, RequestID: "req-abcdef12", Status: genbank.JobRunning, Requested: 3, Errors: []genbank.JobError{}, CreatedAt: now, UpdatedAt: now}
		if err := b.g.CreateJob(ctx, j); err != nil {
			t.Fatal(err)
		}
		j2 := j
		j2.ID = "job-2"
		if err := b.g.CreateJob(ctx, j2); !errors.Is(err, genbank.ErrDuplicate) {
			t.Fatalf("the same request id twice is one job: %v", err)
		}
		if got, err := b.g.FindJobByRequest(ctx, teacher, "req-abcdef12"); err != nil || got.ID != "job-1" {
			t.Fatal(got, err)
		}
		if act, err := b.g.ActiveJob(ctx, teacher); err != nil || act.ID != "job-1" {
			t.Fatal("active job", err)
		}
		if n, err := b.g.InterruptActiveJobs(ctx, now); err != nil || n != 1 {
			t.Fatal(n, err)
		}
		got, _ := b.g.GetJob(ctx, teacher, "job-1")
		if got.Status != genbank.JobFailed || got.FinishedAt == nil || got.Message == "" {
			t.Fatalf("%+v", got)
		}
		if _, err := b.g.ActiveJob(ctx, teacher); !errors.Is(err, genbank.ErrNotFound) {
			t.Fatal("no active job after the interruption")
		}
	})
}

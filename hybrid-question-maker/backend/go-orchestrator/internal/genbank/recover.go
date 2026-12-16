package genbank

import (
	"context"
	"fmt"
	"time"
)

// CountQuestions tallies questions the way a job / set reports them.
func CountQuestions(qs []Question) Counts {
	var c Counts
	for _, q := range qs {
		c.Total++
		if q.ReviewStatus == ReviewRejected {
			c.Rejected++
		}
		switch q.VerificationStatus {
		case Verified:
			c.Verified++
		case NeedsReview:
			c.NeedsReview++
		case Unverified:
			c.Unverified++
		default:
			c.VerificationError++
		}
	}
	return c
}

// RecoverInterrupted repairs what a restart leaves behind. A job that was queued or running when the server stopped cannot be
// running any more, and its question set must not be left "generating" for ever (a set in that state cannot be used for a test).
// The truth is what is actually saved:
//
//   - questions were saved: the job becomes "partial" (or "completed" if the last question had just been saved) and the set is
//     released with the real counts - the teacher keeps everything that was created and can resume the remaining ones;
//   - nothing was saved: the job is "failed" and the empty set is removed, exactly as a normal failed generation does.
//
// It returns the number of jobs it repaired.
func RecoverInterrupted(ctx context.Context, st Store, at time.Time) (int, error) {
	jobs, err := st.ListActiveJobs(ctx)
	if err != nil {
		return 0, err
	}
	n := 0
	for _, j := range jobs {
		var qs []Question
		if j.SetID != "" {
			if qs, _, err = st.SearchQuestions(ctx, j.Owner, QFilter{SetID: j.SetID, InSetOrder: true, Limit: 500}); err != nil {
				return n, err
			}
		}
		const why = "The server restarted while this job was running."
		j.FinishedAt, j.UpdatedAt = &at, at
		if len(qs) == 0 {
			j.Status, j.Message, j.Generated, j.Counts = JobFailed, why+" No question had been created yet.", 0, Counts{}
			if j.SetID != "" {
				_ = st.DeleteSet(ctx, j.Owner, j.SetID)
				j.SetID = ""
			}
		} else {
			j.Generated, j.Counts = len(qs), CountQuestions(qs)
			setStatus := SetPartial
			if j.Generated >= j.Requested {
				j.Status, j.Message, setStatus = JobCompleted, fmt.Sprintf("All %d questions were created.", j.Generated), SetComplete
			} else {
				j.Status, j.Message = JobPartial, fmt.Sprintf("%s %d of %d questions were saved; you can create the rest.", why, j.Generated, j.Requested)
			}
			if set, gerr := st.GetSet(ctx, j.Owner, j.SetID); gerr == nil {
				set.Counts, set.Status, set.UpdatedAt, set.Version = j.Counts, setStatus, at, set.Version+1
				if uerr := st.UpdateSet(ctx, set); uerr != nil {
					return n, uerr
				}
			}
		}
		if err := st.UpdateJob(ctx, j); err != nil {
			return n, err
		}
		n++
	}
	return n, nil
}

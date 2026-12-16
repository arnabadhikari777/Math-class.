package api

import (
	"errors"
	"net/http"
	"strconv"
	"strings"
	"time"
	"unicode"

	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/difficulty"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/qsets"
	"hybridquestionmaker/orchestrator/internal/timeutil"
)

// Phase 2 endpoints: academic categories, question generation, question sets, question search and tests. Every route except
// /meta/time requires the teacher's session; every record is scoped to the signed-in teacher (the owner).
func (s *Server) buildPhase2Routes(p string) {
	s.handle("GET", p+"/meta/time", false, s.metaTime)
	s.handle("GET", p+"/meta/difficulty", true, s.metaDifficulty)

	s.handle("GET", p+"/categories", true, s.listCategories)
	s.handle("POST", p+"/categories", true, s.createCategory)
	s.handle("GET", p+"/categories/{id}", true, s.getCategory)
	s.handle("PATCH", p+"/categories/{id}", true, s.patchCategory)
	s.handle("POST", p+"/categories/{id}/archive", true, s.archiveCategory)
	s.handle("POST", p+"/categories/{id}/restore", true, s.restoreCategory)
	s.handle("DELETE", p+"/categories/{id}", true, s.deleteCategory)
	s.handle("POST", p+"/curriculum/import", true, s.importCurriculum)

	s.handle("POST", p+"/generation/jobs", true, s.startGeneration)
	s.handle("GET", p+"/generation/jobs", true, s.listJobs)
	s.handle("GET", p+"/generation/jobs/{id}", true, s.getJob)
	s.handle("POST", p+"/generation/jobs/{id}/cancel", true, s.cancelJob)
	s.handle("POST", p+"/generation/jobs/{id}/resume", true, s.resumeJob)

	s.handle("GET", p+"/qsets", true, s.listQSets)
	s.handle("GET", p+"/qsets/{id}", true, s.getQSet)
	s.handle("PATCH", p+"/qsets/{id}", true, s.patchQSet)
	s.handle("DELETE", p+"/qsets/{id}", true, s.deleteQSet)
	s.handle("POST", p+"/qsets/{id}/tests", true, s.startTest)
	s.handle("GET", p+"/qsets/{id}/attempts", true, s.listAttempts)

	s.handle("GET", p+"/generated-questions", true, s.searchQuestions)
	s.handle("PATCH", p+"/generated-questions/{id}/review", true, s.reviewQuestion)

	s.handle("GET", p+"/tests/{id}", true, s.getTest)
	s.handle("PUT", p+"/tests/{id}/answers", true, s.saveAnswer)
	s.handle("POST", p+"/tests/{id}/submit", true, s.submitTest)
}

func (s *Server) phase2(w http.ResponseWriter, r *http.Request) bool {
	if s.Curriculum == nil || s.Generation == nil || s.Sets == nil {
		fail(w, r, 503, "phase2_unavailable", "Question generation is not configured on this server", nil)
		return false
	}
	return true
}

func q(r *http.Request, k string) string { return strings.TrimSpace(r.URL.Query().Get(k)) }

func qInt(w http.ResponseWriter, r *http.Request, k string, def, min, max int) (int, bool) {
	v := q(r, k)
	if v == "" {
		return def, true
	}
	n, err := strconv.Atoi(v)
	if err != nil || n < min || n > max {
		fail(w, r, 400, "invalid_parameter", k+" must be a whole number from "+strconv.Itoa(min)+" to "+strconv.Itoa(max), nil)
		return 0, false
	}
	return n, true
}

// p2Fail maps domain errors to the API error envelope.
func p2Fail(w http.ResponseWriter, r *http.Request, err error) {
	var inUse *curriculum.InUseError
	var busy *generation.BusyError
	var verr *generation.ValidationError
	var nores *generation.NotResumableError
	switch {
	case errors.As(err, &nores):
		fail(w, r, 409, "job_not_resumable", nores.Error(), nil)
	case errors.As(err, &verr):
		fail(w, r, 422, "invalid_selection", verr.Error(), map[string]any{"fields": verr.Fields})
	case errors.As(err, &busy):
		fail(w, r, 409, "generation_in_progress", "A generation is already running. Wait for it to finish or stop it first.", map[string]any{"job_id": busy.JobID})
	case errors.As(err, &inUse):
		fail(w, r, 409, "category_in_use", "This category still contains questions or sub-categories, so it cannot be deleted. Archive it instead.", map[string]any{"children": inUse.Children, "questions": inUse.Questions})
	case errors.Is(err, curriculum.ErrNotFound), errors.Is(err, genbank.ErrNotFound):
		fail(w, r, 404, "not_found", "Not found", nil)
	case errors.Is(err, curriculum.ErrDuplicate):
		fail(w, r, 409, "duplicate_category", "A category with this name already exists here", nil)
	case errors.Is(err, curriculum.ErrConflict), errors.Is(err, genbank.ErrConflict):
		fail(w, r, 409, "version_conflict", "This item was changed somewhere else. Reload and try again.", nil)
	case errors.Is(err, curriculum.ErrInactive):
		fail(w, r, 409, "category_archived", err.Error(), nil)
	case errors.Is(err, curriculum.ErrWrongChain), errors.Is(err, curriculum.ErrInvalid), errors.Is(err, qsets.ErrInvalid):
		fail(w, r, 422, "invalid_request", err.Error(), nil)
	case errors.Is(err, qsets.ErrSubmitted):
		fail(w, r, 409, "test_submitted", "This test has already been submitted.", nil)
	case errors.Is(err, qsets.ErrEmptySet):
		fail(w, r, 409, "empty_set", "This set has no usable questions.", nil)
	case errors.Is(err, qsets.ErrBusySet):
		fail(w, r, 409, "set_generating", "This set is still being generated.", nil)
	default:
		s := "The request could not be completed"
		fail(w, r, 500, "internal_error", s, nil)
	}
}

// ---- meta ---------------------------------------------------------------------------------------------------------

// metaTime shows how the server reads the clock (used to verify the IST behaviour after deployment).
func (s *Server) metaTime(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	now := timeutil.NowUTC()
	ok(w, 200, map[string]any{"utc": now.Format(time.RFC3339), "ist": timeutil.ToIST(now).Format(time.RFC3339), "ist_display": timeutil.FormatIST(now),
		"timezone": "Asia/Kolkata", "utc_offset": "+05:30", "ist_date": timeutil.ISTDate(now)})
}

func (s *Server) metaDifficulty(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	ok(w, 200, map[string]any{"levels": difficulty.All()})
}

// ---- categories ---------------------------------------------------------------------------------------------------

func (s *Server) listCategories(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	kind := curriculum.Kind(q(r, "kind"))
	if kind != "" && !kind.Valid() {
		fail(w, r, 400, "invalid_parameter", "kind must be class, subject, chapter or topic", nil)
		return
	}
	f := curriculum.Filter{Kind: kind, ParentID: q(r, "parent_id"), ClassID: q(r, "class_id"), SubjectID: q(r, "subject_id"), ChapterID: q(r, "chapter_id"),
		Q: cleanSearch(q(r, "q")), IncludeArchived: q(r, "include_archived") == "true"}
	cats, err := s.Curriculum.List(r.Context(), principalOf(r).Name, f, q(r, "counts") != "false")
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, map[string]any{"categories": cats, "total": len(cats)})
}

type categoryBody struct {
	Kind        string `json:"kind"`
	ParentID    string `json:"parent_id"`
	Name        string `json:"name"`
	Description string `json:"description"`
	Order       *int   `json:"order"`
}

func (s *Server) createCategory(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	var b categoryBody
	if !readJSON(w, r, &b) {
		return
	}
	c, err := s.Curriculum.Create(r.Context(), principalOf(r).Name, curriculum.CreateInput{Kind: curriculum.Kind(b.Kind), ParentID: b.ParentID, Name: b.Name, Description: b.Description, Order: b.Order})
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 201, c)
}

func (s *Server) getCategory(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	c, err := s.Curriculum.Get(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, c)
}

func (s *Server) patchCategory(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	var b struct {
		Name        *string `json:"name"`
		Description *string `json:"description"`
		Order       *int    `json:"order"`
		ParentID    *string `json:"parent_id"`
		Version     *int    `json:"version"`
	}
	if !readJSON(w, r, &b) {
		return
	}
	c, err := s.Curriculum.Update(r.Context(), principalOf(r).Name, v["id"], curriculum.Patch{Name: b.Name, Description: b.Description, Order: b.Order, ParentID: b.ParentID, Version: b.Version})
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, c)
}

func (s *Server) archiveCategory(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	c, err := s.Curriculum.Archive(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, c)
}

func (s *Server) restoreCategory(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	c, err := s.Curriculum.Restore(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, c)
}

func (s *Server) deleteCategory(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	if q(r, "confirm") != "true" {
		fail(w, r, 400, "confirmation_required", "Add confirm=true to confirm the deletion", nil)
		return
	}
	if err := s.Curriculum.Delete(r.Context(), principalOf(r).Name, v["id"]); err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, map[string]any{"deleted": true})
}

func (s *Server) importCurriculum(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	var doc curriculum.ImportDoc
	if !readJSON(w, r, &doc) {
		return
	}
	rep, err := s.Curriculum.Import(r.Context(), principalOf(r).Name, doc)
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, rep)
}

// ---- generation ---------------------------------------------------------------------------------------------------

func (s *Server) startGeneration(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	p := principalOf(r)
	if okRate, retry := s.limiter.Allow("generate:" + p.Name); !okRate {
		w.Header().Set("Retry-After", itoa(int(retry.Seconds())+1))
		fail(w, r, 429, "too_many_requests", "Too many requests; wait a moment", nil)
		return
	}
	var req generation.Request // the teacher sends selections only: unknown fields (a prompt, a question type ...) are refused
	if !readJSON(w, r, &req) {
		return
	}
	job, existing, err := s.Generation.Start(r.Context(), p.Name, req)
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	status := 202
	if existing {
		status = 200
	}
	ok(w, status, map[string]any{"job": job, "already_started": existing})
}

func (s *Server) listJobs(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	jobs, err := s.Generation.Store.ListJobs(r.Context(), principalOf(r).Name, 30)
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, map[string]any{"jobs": jobs})
}

func (s *Server) getJob(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	j, err := s.Generation.Store.GetJob(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, j)
}

func (s *Server) cancelJob(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	j, err := s.Generation.Cancel(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 202, j)
}

// resumeJob continues a stopped generation (same job, same set, same request id) for ONLY the questions that are still missing.
func (s *Server) resumeJob(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	p := principalOf(r)
	if okRate, retry := s.limiter.Allow("generate:" + p.Name); !okRate {
		w.Header().Set("Retry-After", itoa(int(retry.Seconds())+1))
		fail(w, r, 429, "too_many_requests", "Too many requests; wait a moment", nil)
		return
	}
	j, running, err := s.Generation.Resume(r.Context(), p.Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	status := 202
	if running {
		status = 200
	}
	ok(w, status, map[string]any{"job": j, "already_running": running})
}

// ---- question sets ------------------------------------------------------------------------------------------------

func dateRange(w http.ResponseWriter, r *http.Request) (from, to time.Time, good bool) {
	from, to, err := timeutil.RangeBoundsUTC(q(r, "created_from"), q(r, "created_to"))
	if err != nil {
		fail(w, r, 400, "invalid_parameter", "Dates must look like YYYY-MM-DD (Indian dates): "+err.Error(), nil)
		return from, to, false
	}
	return from, to, true
}

func (s *Server) listQSets(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	from, to, good := dateRange(w, r)
	if !good {
		return
	}
	diff, good := qInt(w, r, "difficulty", 0, 1, 10)
	if !good {
		return
	}
	limit, good := qInt(w, r, "limit", 20, 1, 100)
	if !good {
		return
	}
	skip, good := qInt(w, r, "skip", 0, 0, 1000000)
	if !good {
		return
	}
	out, err := s.Sets.ListSets(r.Context(), principalOf(r).Name, genbank.SFilter{ClassID: q(r, "class_id"), SubjectID: q(r, "subject_id"), ChapterID: q(r, "chapter_id"), TopicID: q(r, "topic_id"),
		Difficulty: diff, SavedOnly: q(r, "saved") == "true", CreatedFrom: from, CreatedTo: to, Limit: limit, Skip: skip})
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, out)
}

func (s *Server) getQSet(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	d, err := s.Sets.GetSet(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, d)
}

func (s *Server) patchQSet(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	var b struct {
		Title *string `json:"title"`
		Saved *bool   `json:"saved"`
	}
	if !readJSON(w, r, &b) {
		return
	}
	sv, err := s.Sets.UpdateSet(r.Context(), principalOf(r).Name, v["id"], b.Title, b.Saved)
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, sv)
}

func (s *Server) deleteQSet(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	if q(r, "confirm") != "true" {
		fail(w, r, 400, "confirmation_required", "Add confirm=true to confirm the deletion", nil)
		return
	}
	n, err := s.Sets.DeleteSet(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, map[string]any{"deleted": true, "questions_deleted": n})
}

// ---- question search ----------------------------------------------------------------------------------------------

var verificationStatuses = map[string]bool{genbank.Verified: true, genbank.NeedsReview: true, genbank.Unverified: true, genbank.VerificationError: true}

func (s *Server) searchQuestions(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	from, to, good := dateRange(w, r)
	if !good {
		return
	}
	diff, good := qInt(w, r, "difficulty", 0, 1, 10)
	if !good {
		return
	}
	limit, good := qInt(w, r, "limit", 20, 1, 100)
	if !good {
		return
	}
	skip, good := qInt(w, r, "skip", 0, 0, 1000000)
	if !good {
		return
	}
	status := strings.ToUpper(q(r, "status"))
	if status != "" && !verificationStatuses[status] {
		fail(w, r, 400, "invalid_parameter", "status must be VERIFIED, NEEDS_REVIEW, UNVERIFIED or VERIFICATION_ERROR", nil)
		return
	}
	review := q(r, "review")
	if review != "" && review != genbank.ReviewPending && review != genbank.ReviewApproved && review != genbank.ReviewRejected {
		fail(w, r, 400, "invalid_parameter", "review must be pending, approved or rejected", nil)
		return
	}
	out, err := s.Sets.SearchQuestions(r.Context(), principalOf(r).Name, genbank.QFilter{SetID: q(r, "set_id"), ClassID: q(r, "class_id"), SubjectID: q(r, "subject_id"),
		ChapterID: q(r, "chapter_id"), TopicID: q(r, "topic_id"), Difficulty: diff, VerificationStatus: status, ReviewStatus: review, CreatedFrom: from, CreatedTo: to,
		Text: cleanSearch(q(r, "q")), Limit: limit, Skip: skip})
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, out)
}

func (s *Server) reviewQuestion(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	var b struct {
		Action string `json:"action"`
		Answer string `json:"answer"`
	}
	if !readJSON(w, r, &b) {
		return
	}
	qv, err := s.Sets.Review(r.Context(), principalOf(r).Name, v["id"], b.Action, b.Answer)
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, qv)
}

// ---- tests --------------------------------------------------------------------------------------------------------

func (s *Server) startTest(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	a, err := s.Sets.StartTest(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 201, a)
}

func (s *Server) listAttempts(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	as, err := s.Sets.ListAttempts(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, map[string]any{"attempts": as})
}

func (s *Server) getTest(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	a, err := s.Sets.GetAttempt(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, a)
}

func (s *Server) saveAnswer(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	var b struct {
		QuestionID string `json:"question_id"`
		Option     string `json:"option"`
	}
	if !readJSON(w, r, &b) {
		return
	}
	a, err := s.Sets.SaveAnswer(r.Context(), principalOf(r).Name, v["id"], b.QuestionID, b.Option)
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, a)
}

func (s *Server) submitTest(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if !s.phase2(w, r) {
		return
	}
	a, err := s.Sets.Submit(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		p2Fail(w, r, err)
		return
	}
	ok(w, 200, a)
}

// maxSearchRunes caps a free-text search; nothing a teacher types into a search box is longer.
const maxSearchRunes = 200

// cleanSearch makes user-typed search text safe for every store. The text ends up inside a MongoDB regular expression, and MongoDB rejects
// an embedded NUL byte (and BSON rejects invalid UTF-8), which used to surface as an HTTP 500 for a request that is merely odd.
// Invalid UTF-8 and control characters are dropped, runs of whitespace become one space, and the length is capped. An all-junk search
// becomes an empty one (= no text filter), exactly like an empty search box.
func cleanSearch(s string) string {
	s = strings.ToValidUTF8(s, "")
	var b strings.Builder
	space := false
	for _, r := range s {
		switch {
		case unicode.IsSpace(r):
			space = b.Len() > 0
		case unicode.IsControl(r) || r == '\uFFFD' || r == '\u2028' || r == '\u2029':
			// dropped
		default:
			if space {
				b.WriteByte(' ')
				space = false
			}
			b.WriteRune(r)
		}
	}
	out := b.String()
	if rs := []rune(out); len(rs) > maxSearchRunes {
		out = string(rs[:maxSearchRunes])
	}
	return strings.TrimSpace(out)
}

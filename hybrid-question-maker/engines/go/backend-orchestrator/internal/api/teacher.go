package api

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/questions"
	"hybridquestionmaker/orchestrator/internal/service"
)

const (
	sessionIssuer   = "hybrid-question-maker"
	sessionAudience = "hybrid-api"
	manualSetName   = "Manual questions"
	maxBodyBytes    = 256 << 10
)

func (s *Server) buildTeacherRoutes(p string) {
	s.handle("POST", p+"/auth/sso/exchange", false, s.ssoExchange)
	s.handle("POST", p+"/auth/session/refresh", true, s.sessionRefresh)
	s.handle("GET", p+"/auth/me", true, s.me)

	s.handle("GET", p+"/question-sets", true, s.listSets)
	s.handle("GET", p+"/question-sets/{id}", true, s.getSet)
	s.handle("PATCH", p+"/question-sets/{id}", true, s.renameSet)
	s.handle("DELETE", p+"/question-sets/{id}", true, s.deleteSet)

	s.handle("GET", p+"/questions", true, s.listQuestions)
	s.handle("POST", p+"/questions", true, s.createQuestion)
	s.handle("POST", p+"/questions/bulk-delete", true, s.bulkDelete)
	s.handle("POST", p+"/questions/export", true, s.exportQuestions)
	s.handle("GET", p+"/questions/{id}", true, s.getQuestion)
	s.handle("PATCH", p+"/questions/{id}", true, s.patchQuestion)
	s.handle("DELETE", p+"/questions/{id}", true, s.deleteQuestion)
	s.handle("PUT", p+"/questions/{id}/image", true, s.attachImage)
	s.handle("DELETE", p+"/questions/{id}/image", true, s.detachImage)
}

// ---- helpers --------------------------------------------------------------------------------------------

func (s *Server) bank(w http.ResponseWriter, r *http.Request) questions.Store {
	q := s.svc.Questions()
	if q == nil {
		fail(w, r, 503, "question_store_unavailable", "The question bank is not configured on this server", nil)
	}
	return q
}

func readJSON(w http.ResponseWriter, r *http.Request, v any) bool {
	mt := r.Header.Get("Content-Type")
	if !strings.HasPrefix(strings.ToLower(mt), "application/json") {
		fail(w, r, 415, "unsupported_media_type", "Send application/json", nil)
		return false
	}
	b, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxBodyBytes))
	if err != nil {
		fail(w, r, 413, "body_too_large", "The request body is too large", nil)
		return false
	}
	dec := json.NewDecoder(strings.NewReader(string(b)))
	dec.DisallowUnknownFields()
	if err := dec.Decode(v); err != nil {
		fail(w, r, 400, "invalid_json", "The request body is not valid for this endpoint", nil)
		return false
	}
	return true
}

func storeFail(w http.ResponseWriter, r *http.Request, err error) {
	switch {
	case errors.Is(err, questions.ErrNotFound):
		fail(w, r, 404, "not_found", "Not found", nil)
	case errors.Is(err, questions.ErrConflict):
		fail(w, r, 409, "version_conflict", err.Error(), nil)
	case errors.Is(err, questions.ErrDuplicate):
		fail(w, r, 409, "duplicate_question", err.Error(), nil)
	default:
		fail(w, r, 500, "internal_error", "The question bank could not complete the request", nil)
	}
}

func engineFail(w http.ResponseWriter, r *http.Request, e *contract.Error) {
	status := 502
	if e.Retryable {
		status = 503
	}
	fail(w, r, status, e.Code, e.Message, nil)
}

// ---- sign-in -----------------------------------------------------------------------------------------------

func (s *Server) ssoExchange(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if s.cfg.SSOSecret == "" || s.cfg.SessionSecret == "" {
		fail(w, r, 503, "sso_not_configured", "Single sign-on is not configured on this server", nil)
		return
	}
	if okRate, retry := s.limiter.Allow("sso-exchange"); !okRate {
		w.Header().Set("Retry-After", strconv.Itoa(int(retry.Seconds())+1))
		fail(w, r, 429, "too_many_requests", "Too many sign-in attempts; wait a moment", nil)
		return
	}
	var body struct {
		Token string `json:"token"`
	}
	if !readJSON(w, r, &body) {
		return
	}
	now := time.Now()
	c, err := auth.Verify([]byte(s.cfg.SSOSecret), body.Token, now, auth.Want{Issuer: s.cfg.SSOIssuer, Audience: s.cfg.SSOAudience, Typ: auth.TypLaunch, MaxLife: auth.MaxLaunchWindow})
	if err != nil {
		fail(w, r, 401, "invalid_token", "The sign-in link is invalid or has expired. Open Hybrid Question Maker again from Math Class.", nil)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
	defer cancel()
	first, nerr := s.nonces.Use(ctx, c.Jti, time.Unix(c.Exp, 0))
	if nerr != nil {
		s.log.Error("nonce store failed", "error", nerr.Error())
		fail(w, r, 503, "sso_unavailable", "Sign-in is temporarily unavailable; try again", nil)
		return
	}
	if !first { // replay
		s.log.Warn("sso token replay refused", "sub", c.Sub)
		fail(w, r, 401, "invalid_token", "The sign-in link is invalid or has expired. Open Hybrid Question Maker again from Math Class.", nil)
		return
	}
	tok, exp := s.newSession(c.Sub, c.Name, now, now)
	ok(w, 200, map[string]any{"session_token": tok, "expires_at": exp.UTC().Format(time.RFC3339), "teacher": map[string]any{"id": c.Sub, "name": c.Name}})
}

func (s *Server) newSession(sub, name string, authTime, now time.Time) (string, time.Time) {
	exp := now.Add(s.cfg.SessionTTL)
	if limit := authTime.Add(s.cfg.SessionMaxAge); exp.After(limit) {
		exp = limit
	}
	return auth.Sign([]byte(s.cfg.SessionSecret), auth.Claims{Iss: sessionIssuer, Aud: sessionAudience, Sub: sub, Name: name, Typ: auth.TypSession,
		Iat: now.Unix(), Exp: exp.Unix(), AuthTime: authTime.Unix()}), exp
}

func (s *Server) sessionRefresh(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	tok := strings.TrimSpace(strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer "))
	c, err := auth.Verify([]byte(s.cfg.SessionSecret), tok, time.Now(), auth.Want{Issuer: sessionIssuer, Audience: sessionAudience, Typ: auth.TypSession})
	if err != nil || c.AuthTime == 0 {
		fail(w, r, 400, "not_a_session", "Only a signed-in session can be refreshed", nil)
		return
	}
	now := time.Now()
	at := time.Unix(c.AuthTime, 0)
	if now.Sub(at) >= s.cfg.SessionMaxAge {
		fail(w, r, 401, "session_expired", "The session reached its maximum age; open Hybrid Question Maker again from Math Class", nil)
		return
	}
	t, exp := s.newSession(c.Sub, c.Name, at, now)
	ok(w, 200, map[string]any{"session_token": t, "expires_at": exp.UTC().Format(time.RFC3339)})
}

func (s *Server) me(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	p := principalOf(r)
	ok(w, 200, map[string]any{"id": p.Name, "name": p.DisplayName})
}

// ---- question sets ---------------------------------------------------------------------------------------

func (s *Server) listSets(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	list, err := st.ListSets(r.Context(), principalOf(r).Name, 100)
	if err != nil {
		storeFail(w, r, err)
		return
	}
	if list == nil {
		list = []questions.Set{}
	}
	ok(w, 200, map[string]any{"sets": list})
}

func (s *Server) getSet(w http.ResponseWriter, r *http.Request, v map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	set, err := st.GetSet(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		storeFail(w, r, err)
		return
	}
	ok(w, 200, set)
}

func (s *Server) renameSet(w http.ResponseWriter, r *http.Request, v map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	var b struct {
		Name string `json:"name"`
	}
	if !readJSON(w, r, &b) {
		return
	}
	n := strings.TrimSpace(b.Name)
	if n == "" || utf8.RuneCountInString(n) > 120 {
		fail(w, r, 400, "invalid_name", "The name must be 1 to 120 characters", nil)
		return
	}
	p := principalOf(r)
	if err := st.UpdateSet(r.Context(), p.Name, v["id"], &n, nil, nil, nil); err != nil {
		storeFail(w, r, err)
		return
	}
	set, _ := st.GetSet(r.Context(), p.Name, v["id"])
	ok(w, 200, set)
}

func (s *Server) deleteSet(w http.ResponseWriter, r *http.Request, v map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	n, err := st.DeleteSet(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		storeFail(w, r, err)
		return
	}
	ok(w, 200, map[string]any{"deleted_questions": n})
}

// recount refreshes a set's summary after questions were added, edited or removed.
func (s *Server) recount(ctx context.Context, st questions.Store, owner, setID string) {
	prev, err := st.GetSet(ctx, owner, setID)
	if err != nil {
		return
	}
	c, err := questions.Recount(ctx, st, owner, setID, prev.Counts)
	if err != nil {
		return
	}
	_ = st.UpdateSet(ctx, owner, setID, nil, &c, nil, nil)
}

// ---- questions --------------------------------------------------------------------------------------------

func boolParam(r *http.Request, k string) *bool {
	switch r.URL.Query().Get(k) {
	case "1", "true":
		t := true
		return &t
	case "0", "false":
		f := false
		return &f
	}
	return nil
}

func (s *Server) listQuestions(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	q := r.URL.Query()
	limit, _ := strconv.Atoi(q.Get("limit"))
	skip, _ := strconv.Atoi(q.Get("skip"))
	if limit <= 0 || limit > 200 {
		limit = 50
	}
	if skip < 0 {
		skip = 0
	}
	f := questions.Filter{SetID: q.Get("set_id"), JobID: q.Get("job_id"), Status: q.Get("status"), Subject: q.Get("subject"), Topic: q.Get("topic"),
		Difficulty: q.Get("difficulty"), Language: q.Get("language"), Q: strings.TrimSpace(q.Get("q")), RequiresImage: boolParam(r, "requires_image"),
		HasImage: boolParam(r, "has_image"), Saved: boolParam(r, "saved"), Limit: limit, Skip: skip}
	if utf8.RuneCountInString(f.Q) > 100 {
		fail(w, r, 400, "invalid_query", "The search text is too long", nil)
		return
	}
	list, total, err := st.ListQuestions(r.Context(), principalOf(r).Name, f)
	if err != nil {
		storeFail(w, r, err)
		return
	}
	if list == nil {
		list = []questions.Question{}
	}
	ok(w, 200, map[string]any{"questions": list, "total": total, "limit": limit, "skip": skip})
}

func (s *Server) getQuestion(w http.ResponseWriter, r *http.Request, v map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	q, err := st.GetQuestion(r.Context(), principalOf(r).Name, v["id"])
	if err != nil {
		storeFail(w, r, err)
		return
	}
	ok(w, 200, q)
}

func rawOf(q questions.Question) map[string]any {
	m := map[string]any{"question_text": q.QuestionText, "options": q.Options, "correct_option": nilIfEmpty(q.CorrectOption), "explanation": q.Explanation,
		"subject": nilIfEmpty(q.Subject), "topic": nilIfEmpty(q.Topic), "difficulty": q.Difficulty, "language": q.Language, "requires_image": q.RequiresImage,
		"flags": q.Flags, "answer_verified": q.AnswerVerified, "teacher_reviewed": q.Reviewed, "confidence": q.Confidence,
		"source_answer": nilIfEmpty(q.SourceAnswer), "source_answer_found": q.SourceAnswerFound, "answer_source": q.AnswerSource, "answer_match_status": q.AnswerMatchStatus,
		"verification_method": q.VerificationMethod, "verification_confidence": q.VerificationConfidence, "verification_issues": q.VerificationIssues,
		"origin": q.Origin, "ai_provider": nilIfEmpty(q.AIProvider), "ai_model": nilIfEmpty(q.AIModel), "ai_level": nilIfEmpty(q.AILevel), "original_text": nilIfEmpty(q.OriginalText),
		"source_solution": nilIfEmpty(q.SourceSolution), "extraction_method": nilIfEmpty(q.ExtractionMethod), "metadata_source": q.MetadataSource,
		"ocr_confidence": q.OCRConfidence, "source_number": q.SourceNumber, "chunk_index": q.ChunkIndex}
	if q.Source.FileName != nil || q.Source.PageNumber != nil {
		m["source"] = map[string]any{"file_name": q.Source.FileName, "page_number": q.Source.PageNumber}
	}
	return m
}

func nilIfEmpty(p *string) any {
	if p == nil || strings.TrimSpace(*p) == "" {
		return nil
	}
	return *p
}

func (s *Server) patchQuestion(w http.ResponseWriter, r *http.Request, v map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	p := principalOf(r)
	cur, err := st.GetQuestion(r.Context(), p.Name, v["id"])
	if err != nil {
		storeFail(w, r, err)
		return
	}
	var b struct {
		questions.Patch
		Version *int `json:"version"`
	}
	if !readJSON(w, r, &b) {
		return
	}
	if b.Version != nil && *b.Version != cur.Version {
		fail(w, r, 409, "version_conflict", questions.ErrConflict.Error(), nil)
		return
	}
	raw := rawOf(cur)
	content := false
	if b.QuestionText != nil {
		raw["question_text"], content = *b.QuestionText, true
	}
	if b.Options != nil {
		raw["options"], content = *b.Options, true
	}
	if b.CorrectOption != nil {
		if *b.CorrectOption == "" {
			raw["correct_option"], raw["answer_source"] = nil, "none"
		} else {
			// the teacher decided: the answer is theirs now (and any earlier AI/SymPy "verified" mark described a different answer)
			raw["correct_option"], raw["answer_source"] = *b.CorrectOption, "teacher"
		}
		raw["verification_method"], raw["verification_confidence"], raw["verification_issues"] = "none", nil, []string{}
		content = true
	}
	if b.Explanation != nil {
		raw["explanation"], content = *b.Explanation, true
	}
	if b.Subject != nil {
		raw["subject"], raw["metadata_source"] = *b.Subject, "teacher"
	}
	if b.Topic != nil {
		raw["topic"], raw["metadata_source"] = *b.Topic, "teacher"
	}
	if b.Difficulty != nil {
		raw["difficulty"], raw["metadata_source"] = *b.Difficulty, "teacher"
	}
	if b.RequiresImage != nil {
		raw["requires_image"] = *b.RequiresImage
	}
	// editing the content means the old approval and the old "verified" mark no longer apply
	reviewed := cur.Reviewed
	if content {
		reviewed, raw["answer_verified"] = false, false
		if b.CorrectOption == nil {   // wording/options changed but the answer was not re-chosen: nothing independent has checked this version
			raw["verification_method"], raw["verification_confidence"] = "none", nil
		}
	}
	if b.Reviewed != nil {
		reviewed = *b.Reviewed
	}
	raw["teacher_reviewed"] = reviewed
	if q := cur.TeacherImage; q != nil {
		raw["teacher_image"] = q
	}
	val, jerr := s.svc.ValidateQuestions(r.Context(), []map[string]any{raw})
	if jerr != nil {
		engineFail(w, r, jerr)
		return
	}
	nq := service.FromValidated(val[0], cur.Owner, cur.JobID, cur.SetID, cur.Origin, cur.CreatedAt)
	nq.ID, nq.TeacherImage, nq.SourceFigureRefs = cur.ID, cur.TeacherImage, cur.SourceFigureRefs
	nq.Saved, nq.Version = cur.Saved, cur.Version+1
	nq.AlsoFoundIn = cur.AlsoFoundIn
	if b.Saved != nil {
		nq.Saved = *b.Saved
	}
	nq.TeacherEdited = cur.TeacherEdited || content || b.Subject != nil || b.Topic != nil || b.Difficulty != nil || b.RequiresImage != nil
	nq.UpdatedAt = time.Now().UTC()
	if nq.Confidence == nil {
		nq.Confidence = cur.Confidence
	}
	nq.Flags = cur.Flags
	if err := st.ReplaceQuestion(r.Context(), nq); err != nil {
		storeFail(w, r, err)
		return
	}
	s.recount(r.Context(), st, p.Name, nq.SetID)
	ok(w, 200, nq)
}

func (s *Server) createQuestion(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	p := principalOf(r)
	var b struct {
		SetID         string            `json:"set_id"`
		QuestionText  string            `json:"question_text"`
		Options       map[string]string `json:"options"`
		CorrectOption string            `json:"correct_option"`
		Explanation   string            `json:"explanation"`
		Subject       string            `json:"subject"`
		Topic         string            `json:"topic"`
		Difficulty    string            `json:"difficulty"`
		RequiresImage bool              `json:"requires_image"`
	}
	if !readJSON(w, r, &b) {
		return
	}
	raw := map[string]any{"question_text": b.QuestionText, "options": b.Options, "explanation": b.Explanation, "subject": b.Subject, "topic": b.Topic,
		"difficulty": b.Difficulty, "requires_image": b.RequiresImage, "teacher_reviewed": true}
	raw["answer_source"], raw["origin"] = "none", questions.OriginManual
	if b.CorrectOption != "" {
		raw["correct_option"], raw["answer_source"] = b.CorrectOption, "teacher"
	}
	if strings.TrimSpace(b.Subject) != "" || strings.TrimSpace(b.Topic) != "" {
		raw["metadata_source"] = "teacher"
	}
	val, jerr := s.svc.ValidateQuestions(r.Context(), []map[string]any{raw})
	if jerr != nil {
		engineFail(w, r, jerr)
		return
	}
	ctx := r.Context()
	setID := b.SetID
	if setID != "" {
		if _, err := st.GetSet(ctx, p.Name, setID); err != nil {
			storeFail(w, r, err)
			return
		}
	} else {
		sets, _ := st.ListSets(ctx, p.Name, 200)
		for _, x := range sets {
			if x.Name == manualSetName && x.JobID == "" {
				setID = x.ID
			}
		}
		if setID == "" {
			now := time.Now().UTC()
			set := questions.Set{ID: contract.NewID("set-"), Owner: p.Name, Name: manualSetName, Status: "complete", CreatedAt: now, UpdatedAt: now, SourceFiles: []string{}, History: []questions.Event{}}
			if err := st.CreateSet(ctx, set); err != nil {
				storeFail(w, r, err)
				return
			}
			setID = set.ID
		}
	}
	nq := service.FromValidated(val[0], p.Name, "", setID, questions.OriginManual, time.Now().UTC())
	nq.TeacherEdited = true
	n, dups, err := st.InsertQuestions(ctx, []questions.Question{nq})
	if err != nil {
		storeFail(w, r, err)
		return
	}
	if n == 0 && len(dups) > 0 {
		storeFail(w, r, questions.ErrDuplicate)
		return
	}
	s.recount(ctx, st, p.Name, setID)
	ok(w, 201, nq)
}

func (s *Server) deleteQuestion(w http.ResponseWriter, r *http.Request, v map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	p := principalOf(r)
	cur, err := st.GetQuestion(r.Context(), p.Name, v["id"])
	if err != nil {
		storeFail(w, r, err)
		return
	}
	if _, err := st.DeleteQuestions(r.Context(), p.Name, []string{cur.ID}); err != nil {
		storeFail(w, r, err)
		return
	}
	s.recount(r.Context(), st, p.Name, cur.SetID)
	ok(w, 200, map[string]any{"deleted": 1})
}

type idsBody struct {
	IDs []string `json:"ids"`
}

func validIDs(w http.ResponseWriter, r *http.Request, b idsBody) bool {
	if len(b.IDs) == 0 || len(b.IDs) > 200 {
		fail(w, r, 400, "invalid_ids", "Send between 1 and 200 question ids", nil)
		return false
	}
	return true
}

func (s *Server) bulkDelete(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	var b idsBody
	if !readJSON(w, r, &b) || !validIDs(w, r, b) {
		return
	}
	p := principalOf(r)
	found, _ := st.GetQuestions(r.Context(), p.Name, b.IDs)
	n, err := st.DeleteQuestions(r.Context(), p.Name, b.IDs)
	if err != nil {
		storeFail(w, r, err)
		return
	}
	seen := map[string]bool{}
	for _, q := range found {
		if !seen[q.SetID] {
			seen[q.SetID] = true
			s.recount(r.Context(), st, p.Name, q.SetID)
		}
	}
	ok(w, 200, map[string]any{"deleted": n})
}

// exportQuestions prepares selected questions for Math Class. Questions that are not ready (errors, unreviewed doubts, no answer,
// a required image still missing) are listed with the reason instead of being sent: the teacher fixes them first.
func (s *Server) exportQuestions(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	var b idsBody
	if !readJSON(w, r, &b) || !validIDs(w, r, b) {
		return
	}
	found, err := st.GetQuestions(r.Context(), principalOf(r).Name, b.IDs)
	if err != nil {
		storeFail(w, r, err)
		return
	}
	byID := map[string]questions.Question{}
	for _, q := range found {
		byID[q.ID] = q
	}
	ready, blocked := []map[string]any{}, []map[string]any{}
	for _, id := range b.IDs { // keep the teacher's order
		q, has := byID[id]
		if !has {
			blocked = append(blocked, map[string]any{"id": id, "reason": "Question not found"})
			continue
		}
		if okImp, why := q.Importable(); !okImp {
			blocked = append(blocked, map[string]any{"id": id, "reason": why, "question_text": q.QuestionText})
			continue
		}
		item := map[string]any{"id": q.ID, "question_text": q.QuestionText, "options": q.Options, "correct_option": *q.CorrectOption, "explanation": q.Explanation,
			"subject": q.Subject, "topic": q.Topic, "difficulty": q.Difficulty, "requires_image": q.RequiresImage, "image": q.TeacherImage}
		ready = append(ready, item)
	}
	ok(w, 200, map[string]any{"questions": ready, "blocked": blocked})
}

// ---- image attachment (the picture itself lives in Math Class's image library) ---------------------------------

func (s *Server) attachImage(w http.ResponseWriter, r *http.Request, v map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	var b struct {
		ImageID int    `json:"image_id"`
		URL     string `json:"url"`
		Name    string `json:"name"`
	}
	if !readJSON(w, r, &b) {
		return
	}
	u, err := url.Parse(b.URL)
	okScheme := err == nil && (u.Scheme == "https" || (!s.cfg.Production() && u.Scheme == "http"))
	if b.ImageID < 1 || len(b.URL) > 500 || !okScheme || u.Host == "" || u.User != nil || utf8.RuneCountInString(b.Name) > 200 {
		fail(w, r, 400, "invalid_image", "Choose an image from the Math Class image library", nil)
		return
	}
	s.mutateImage(w, r, st, v["id"], &questions.ImageRef{ID: b.ImageID, URL: b.URL, Name: strings.TrimSpace(b.Name), AttachedAt: time.Now().UTC().Format(time.RFC3339)})
}

func (s *Server) detachImage(w http.ResponseWriter, r *http.Request, v map[string]string) {
	st := s.bank(w, r)
	if st == nil {
		return
	}
	s.mutateImage(w, r, st, v["id"], nil)
}

func (s *Server) mutateImage(w http.ResponseWriter, r *http.Request, st questions.Store, id string, img *questions.ImageRef) {
	p := principalOf(r)
	cur, err := st.GetQuestion(r.Context(), p.Name, id)
	if err != nil {
		storeFail(w, r, err)
		return
	}
	cur.TeacherImage, cur.Version, cur.UpdatedAt, cur.TeacherEdited = img, cur.Version+1, time.Now().UTC(), true
	if err := st.ReplaceQuestion(r.Context(), cur); err != nil {
		storeFail(w, r, err)
		return
	}
	s.recount(r.Context(), st, p.Name, cur.SetID)
	ok(w, 200, cur)
}

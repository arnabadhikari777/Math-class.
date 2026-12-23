// Package generation is the Go workflow that turns a teacher's selections into a saved Question Set:
//
//	validate selections -> resolve category ids -> build the predefined instruction -> (per question)
//	Python question.generate -> validate against the contract -> Rust answer.verify + C++ answer.verify (same params) ->
//	final status -> save the question -> update the job and the set.
//
// Go is the only coordinator: the engines never call each other and never schedule work. The workflow runs in the
// background; the teacher polls the job for progress and sees partial results and clear errors.
package generation

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"regexp"
	"strings"
	"sync"
	"time"

	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/difficulty"
	"hybridquestionmaker/orchestrator/internal/genbank"
	"hybridquestionmaker/orchestrator/internal/genprompt"
	"hybridquestionmaker/orchestrator/internal/scheduler"
	"hybridquestionmaker/orchestrator/internal/timeutil"
	"hybridquestionmaker/orchestrator/internal/verification"
)

const (
	MaxQuestions = 30 // per generation request (documented limit)

	GeminiEngine = "gemini-engine"
	RustEngine   = "answer-verification-rust"
	CppEngine    = "answer-verification-cpp"

	maxAttemptsPerQuestion = 4
	maxConsecutiveFailures = 3
	maxJobErrors           = 40
	avoidLimit             = 30
)

var requestIDRe = regexp.MustCompile(`^[A-Za-z0-9_-]{8,64}$`)

var (
	// ErrBusy: a generation is already running for this teacher.
	ErrBusy = errors.New("a generation is already running")
)

// FieldError is one problem with the teacher's selections.
type FieldError struct {
	Field   string `json:"field"`
	Message string `json:"message"`
}

// ValidationError lists every problem found (all selections are validated before anything starts).
type ValidationError struct{ Fields []FieldError }

func (e *ValidationError) Error() string {
	var parts []string
	for _, f := range e.Fields {
		parts = append(parts, f.Message)
	}
	return strings.Join(parts, "; ")
}

// BusyError carries the running job.
type BusyError struct{ JobID string }

func (e *BusyError) Error() string   { return ErrBusy.Error() }
func (e *BusyError) Is(t error) bool { return t == ErrBusy }

// Runner schedules one engine task (implemented by *scheduler.Scheduler).
type Runner interface {
	Run(ctx context.Context, owner string, spec scheduler.Spec) scheduler.Task
}

// Request is what the teacher selected. There is no prompt, no instruction text, no question type.
type Request struct {
	RequestID  string `json:"request_id"`
	ClassID    string `json:"class_id"`
	SubjectID  string `json:"subject_id"`
	ChapterID  string `json:"chapter_id"`
	TopicID    string `json:"topic_id"`
	Difficulty int    `json:"difficulty"`
	Count      int    `json:"count"`
}

type Service struct {
	Cat      *curriculum.Service
	Store    genbank.Store
	Runner   Runner
	Registry *contracts.Registry // optional: validates every engine answer against the JSON contracts
	Log      *slog.Logger
	Now      func() time.Time

	// Verify runs the old Rust + C++ answer checks. Off by default: the AI engine reviews every question instead.
	Verify bool

	GenerateTimeout time.Duration
	VerifyTimeout   time.Duration

	startMu sync.Mutex
	mu      sync.Mutex
	cancels map[string]context.CancelFunc
	wg      sync.WaitGroup
}

func New(cat *curriculum.Service, st genbank.Store, r Runner, reg *contracts.Registry, log *slog.Logger) *Service {
	if log == nil {
		log = slog.Default()
	}
	return &Service{Cat: cat, Store: st, Runner: r, Registry: reg, Log: log.With("component", "generation"), Now: timeutil.NowUTC,
		GenerateTimeout: 110 * time.Second, VerifyTimeout: 20 * time.Second, cancels: map[string]context.CancelFunc{}}
}

// Wait blocks until every background job has finished (tests and graceful shutdown).
func (s *Service) Wait() { s.wg.Wait() }

func newID(prefix string) string {
	b := make([]byte, 10)
	_, _ = rand.Read(b)
	return prefix + hex.EncodeToString(b)
}

// Validate checks every selection and returns the resolved categories. All problems are reported together.
func (s *Service) Validate(ctx context.Context, owner string, r Request) (curriculum.Resolved, error) {
	var fe []FieldError
	add := func(f, m string) { fe = append(fe, FieldError{f, m}) }
	if r.RequestID != "" && !requestIDRe.MatchString(r.RequestID) {
		add("request_id", "The request id is not valid")
	}
	if r.ClassID == "" {
		add("class_id", "Choose a class")
	}
	if r.SubjectID == "" {
		add("subject_id", "Choose a subject")
	}
	if r.ChapterID == "" {
		add("chapter_id", "Choose a chapter")
	}
	if !difficulty.Valid(r.Difficulty) {
		add("difficulty", "Choose a difficulty level from 1 to 10")
	}
	if r.Count < 1 || r.Count > MaxQuestions {
		add("count", fmt.Sprintf("Choose how many questions (1 to %d)", MaxQuestions))
	}
	var res curriculum.Resolved
	if r.ClassID != "" && r.SubjectID != "" && r.ChapterID != "" {
		var err error
		res, err = s.Cat.Resolve(ctx, owner, r.ClassID, r.SubjectID, r.ChapterID, r.TopicID, true)
		switch {
		case err == nil:
		case errors.Is(err, curriculum.ErrWrongChain):
			add("chapter_id", err.Error())
		case errors.Is(err, curriculum.ErrInactive), errors.Is(err, curriculum.ErrNotFound), errors.Is(err, curriculum.ErrInvalid):
			add("class_id", err.Error())
		default:
			return res, err
		}
	}
	if len(fe) > 0 {
		return res, &ValidationError{Fields: fe}
	}
	return res, nil
}

// Start validates, creates the set and the job, and runs the workflow in the background.
// A repeated request id returns the job that already exists (duplicate protection); a second generation while one is
// running is refused.
func (s *Service) Start(ctx context.Context, owner string, req Request) (job genbank.Job, existing bool, err error) {
	s.startMu.Lock()
	defer s.startMu.Unlock()
	if req.RequestID != "" {
		if j, ferr := s.Store.FindJobByRequest(ctx, owner, req.RequestID); ferr == nil {
			return j, true, nil
		}
	}
	res, err := s.Validate(ctx, owner, req)
	if err != nil {
		return genbank.Job{}, false, err
	}
	if act, aerr := s.Store.ActiveJob(ctx, owner); aerr == nil {
		return act, false, &BusyError{JobID: act.ID}
	}
	if req.RequestID == "" {
		req.RequestID = newID("auto-")
	}
	now := s.Now()
	lv, _ := difficulty.Get(req.Difficulty)
	where := res.Class.Name + " · " + res.Subject.Name + " · " + res.Chapter.Name
	if res.Topic != nil {
		where += " · " + res.Topic.Name
	}
	set := genbank.Set{ID: newID("qs-"), Owner: owner, ClassID: res.Class.ID, SubjectID: res.Subject.ID, ChapterID: res.Chapter.ID, Difficulty: req.Difficulty,
		RequestedCount: req.Count, Status: genbank.SetGenerating, Version: 1, CreatedAt: now, UpdatedAt: now,
		Title: fmt.Sprintf("%s · Level %d %s · %s", where, lv.Number, lv.Name, timeutil.FormatIST(now))}
	if res.Topic != nil {
		set.TopicID = res.Topic.ID
	}
	job = genbank.Job{ID: newID("job-"), Owner: owner, RequestID: req.RequestID, Status: genbank.JobQueued, ClassID: set.ClassID, SubjectID: set.SubjectID,
		ChapterID: set.ChapterID, TopicID: set.TopicID, Difficulty: req.Difficulty, Requested: req.Count, SetID: set.ID, Errors: []genbank.JobError{},
		CreatedAt: now, UpdatedAt: now}
	set.JobID = job.ID
	if err := s.Store.CreateJob(ctx, job); err != nil {
		if errors.Is(err, genbank.ErrDuplicate) {
			if j, ferr := s.Store.FindJobByRequest(ctx, owner, req.RequestID); ferr == nil {
				return j, true, nil
			}
		}
		return genbank.Job{}, false, err
	}
	if err := s.Store.CreateSet(ctx, set); err != nil {
		job.Status, job.Message = genbank.JobFailed, "The question set could not be created."
		_ = s.Store.UpdateJob(ctx, job)
		return job, false, err
	}
	jctx, cancel := context.WithTimeout(context.Background(), time.Duration(req.Count)*5*time.Minute+time.Minute)
	s.mu.Lock()
	s.cancels[job.ID] = cancel
	s.mu.Unlock()
	s.wg.Add(1)
	go func() {
		defer s.wg.Done()
		defer cancel()
		defer func() {
			s.mu.Lock()
			delete(s.cancels, job.ID)
			s.mu.Unlock()
		}()
		s.execute(jctx, owner, job, set, res, nil, 1)
	}()
	return job, false, nil
}

// NotResumableError says why a stopped job cannot be continued.
type NotResumableError struct{ Reason string }

func (e *NotResumableError) Error() string { return e.Reason }

// Resume continues a job that stopped before it had created every requested question (it ended partial, was cancelled, or was cut
// off by a restart) and creates ONLY the missing ones. It is the same job, the same question set and the same request id; nothing
// that was already saved is touched, regenerated or duplicated: the real number of saved questions decides how many are missing, and
// their texts are given to the AI as "do not repeat" (the unique text index remains the final guard). A second call while the job
// is running again simply returns it (alreadyRunning).
func (s *Service) Resume(ctx context.Context, owner, jobID string) (job genbank.Job, alreadyRunning bool, err error) {
	s.startMu.Lock()
	defer s.startMu.Unlock()
	job, err = s.Store.GetJob(ctx, owner, jobID)
	if err != nil {
		return job, false, err
	}
	if job.Active() {
		return job, true, nil
	}
	if act, aerr := s.Store.ActiveJob(ctx, owner); aerr == nil {
		return act, false, &BusyError{JobID: act.ID}
	}
	if job.SetID == "" || job.Generated == 0 {
		return job, false, &NotResumableError{"This generation did not save any question. Start a new generation instead."}
	}
	set, err := s.Store.GetSet(ctx, owner, job.SetID)
	if err != nil {
		return job, false, &NotResumableError{"The question set of this generation no longer exists."}
	}
	existing, _, err := s.Store.SearchQuestions(ctx, owner, genbank.QFilter{SetID: set.ID, InSetOrder: true, Limit: 500})
	if err != nil {
		return job, false, err
	}
	missing := job.Requested - len(existing)
	if missing <= 0 {
		return job, false, &NotResumableError{"All the requested questions already exist."}
	}
	// the categories must still be usable (they may have been archived or renamed since); every problem is reported together
	res, verr := s.Validate(ctx, owner, Request{ClassID: job.ClassID, SubjectID: job.SubjectID, ChapterID: job.ChapterID, TopicID: job.TopicID,
		Difficulty: job.Difficulty, Count: missing})
	if verr != nil {
		return job, false, verr
	}
	var avoid []string
	next := 1
	for _, q := range existing {
		avoid = append(avoid, q.QuestionText)
		if q.Number >= next {
			next = q.Number + 1
		}
	}
	if len(avoid) > avoidLimit {
		avoid = avoid[len(avoid)-avoidLimit:]
	}
	now := s.Now()
	set.Status, set.UpdatedAt, set.Version = genbank.SetGenerating, now, set.Version+1
	if uerr := s.Store.UpdateSet(ctx, set); uerr != nil {
		return job, false, uerr
	}
	job.Status, job.Message, job.FinishedAt, job.UpdatedAt = genbank.JobQueued, "", nil, now
	job.Generated, job.Counts, job.Resumes = len(existing), genbank.CountQuestions(existing), job.Resumes+1
	if uerr := s.Store.UpdateJob(ctx, job); uerr != nil {
		return job, false, uerr
	}
	jctx, cancel := context.WithTimeout(context.Background(), time.Duration(missing)*5*time.Minute+time.Minute)
	s.mu.Lock()
	s.cancels[job.ID] = cancel
	s.mu.Unlock()
	s.wg.Add(1)
	go func() {
		defer s.wg.Done()
		defer cancel()
		defer func() {
			s.mu.Lock()
			delete(s.cancels, job.ID)
			s.mu.Unlock()
		}()
		s.execute(jctx, owner, job, set, res, avoid, next)
	}()
	return job, false, nil
}

// Cancel stops a running job after the question in progress; questions already saved are kept.
func (s *Service) Cancel(ctx context.Context, owner, jobID string) (genbank.Job, error) {
	j, err := s.Store.GetJob(ctx, owner, jobID)
	if err != nil {
		return j, err
	}
	s.mu.Lock()
	c := s.cancels[jobID]
	s.mu.Unlock()
	if c != nil && j.Active() {
		c()
	}
	return j, nil
}

func (s *Service) stamp(j *genbank.Job) { j.UpdatedAt = s.Now() }

func (s *Service) addError(j *genbank.Job, number int, code, msg string) {
	if len(j.Errors) < maxJobErrors {
		j.Errors = append(j.Errors, genbank.JobError{At: s.Now(), Number: number, Code: code, Message: msg})
	}
}

// execute is the whole workflow for one job.
//
// avoid and nextNumber are empty / 1 for a new job; a resumed job passes the texts and the numbering of what is already saved.
func (s *Service) execute(jobCtx context.Context, owner string, job genbank.Job, set genbank.Set, res curriculum.Resolved, avoid []string, nextNumber int) {
	// ctx stops the work (cancel / timeout) but takes effect BETWEEN questions: a question that was already written is still
	// verified and saved, so database writes use a context that is not cancelled together with the job.
	ctx := context.WithoutCancel(jobCtx)
	start := s.Now()
	job.Status, job.StartedAt = genbank.JobRunning, &start
	s.stamp(&job)
	_ = s.Store.UpdateJob(ctx, job)

	className := res.Class.Name
	if n := res.Class.ClassNumber; n >= curriculum.MinClass && n <= curriculum.MaxClass {
		className = fmt.Sprintf("Class %d", n) // clearer for the AI than "SIX"
	}
	sel := genprompt.Selection{ClassName: className, Subject: "Mathematics", Chapter: res.Chapter.Name, Scope: res.Chapter.Description, Difficulty: job.Difficulty}
	if res.Topic != nil {
		sel.Topic = res.Topic.Name
	}
	consecutive := 0
	stopMsg := ""
	cancelled := false

slots:
	for n := job.Generated + 1; n <= job.Requested; n++ { // a resumed job continues after the questions it already has
		saved := false
		for attempt := 1; attempt <= maxAttemptsPerQuestion && !saved; attempt++ {
			if jobCtx.Err() != nil {
				cancelled = errors.Is(jobCtx.Err(), context.Canceled)
				if !cancelled {
					stopMsg = "The generation took too long and was stopped."
				}
				break slots
			}
			q, gerr := s.generateOne(jobCtx, owner, sel, avoid)
			if gerr != nil {
				job.Failed++
				consecutive++
				s.addError(&job, n, gerr.Code, gerr.Message)
				s.Log.Warn("generation attempt failed", "job_id", job.ID, "question", n, "attempt", attempt, "code", gerr.Code)
				if gerr.Fatal || consecutive >= maxConsecutiveFailures {
					stopMsg = gerr.Message
					if !gerr.Fatal {
						stopMsg = "The AI service is not answering reliably: " + gerr.Message
					}
					s.stamp(&job)
					_ = s.Store.UpdateJob(ctx, job)
					break slots
				}
				continue
			}
			// verification by BOTH engines, coordinated here
			rec := verified{Status: genbank.Unverified}
			if s.Verify {
				rec = s.verify(ctx, owner, q)
			}
			now := s.Now()
			gq := genbank.Question{ID: newID("gq-"), SetID: set.ID, JobID: job.ID, Owner: owner, Number: nextNumber,
				ClassID: set.ClassID, SubjectID: set.SubjectID, ChapterID: set.ChapterID, TopicID: set.TopicID, Difficulty: job.Difficulty,
				QuestionType: genbank.TypeMCQ, QuestionText: q.Text, OptionA: q.Options["A"], OptionB: q.Options["B"], OptionC: q.Options["C"], OptionD: q.Options["D"],
				ProposedAnswer: q.Correct, Explanation: q.Explanation, VerificationStatus: rec.Status, Verification: rec.Details,
				GenerationModel: q.Model, GenerationProvider: q.Provider, ReviewStatus: genbank.ReviewPending, AnswerHistory: []genbank.AnswerChange{}, TextKey: genbank.TextKey(q.Text),
				Version: 1, CreatedAt: now, UpdatedAt: now}
			if rec.Final != "" {
				gq.FinalVerifiedAnswer = rec.Final
				gq.AnswerHistory = append(gq.AnswerHistory, genbank.AnswerChange{At: now, From: "", To: rec.Final, By: "system", Reason: "Confirmed independently by both verification engines"})
			}
			if ierr := s.Store.InsertQuestion(ctx, gq); ierr != nil {
				if errors.Is(ierr, genbank.ErrDuplicate) {
					job.Duplicates++ // a duplicate is never saved just to reach the requested count
					avoid = append(avoid, q.Text)
					s.addError(&job, n, "duplicate_question", "The AI wrote a question that already exists; a different one was requested.")
					s.stamp(&job)
					_ = s.Store.UpdateJob(ctx, job)
					continue
				}
				job.Failed++
				s.addError(&job, n, "storage_error", "A question could not be saved.")
				stopMsg = "A question could not be saved to the database."
				break slots
			}
			saved = true
			consecutive = 0
			nextNumber++
			job.Generated++
			avoid = append(avoid, q.Text)
			if len(avoid) > avoidLimit {
				avoid = avoid[len(avoid)-avoidLimit:]
			}
			tally(&job.Counts, rec.Status)
			job.Counts.Total = job.Generated
			s.stamp(&job)
			_ = s.Store.UpdateJob(ctx, job)
		}
		if !saved && stopMsg == "" && jobCtx.Err() == nil {
			s.addError(&job, n, "question_not_created", fmt.Sprintf("Question %d could not be created after %d attempts.", n, maxAttemptsPerQuestion))
		}
	}
	s.finish(owner, &job, set, stopMsg, cancelled)
}

func tally(c *genbank.Counts, status string) {
	switch status {
	case genbank.Verified:
		c.Verified++
	case genbank.NeedsReview:
		c.NeedsReview++
	case genbank.Unverified:
		c.Unverified++
	default:
		c.VerificationError++
	}
}

// finish records the outcome. It uses its own context: the job's context may already be cancelled or expired.
func (s *Service) finish(owner string, job *genbank.Job, set genbank.Set, stopMsg string, cancelled bool) {
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	now := s.Now()
	job.FinishedAt = &now
	switch {
	case cancelled:
		job.Status = genbank.JobCancelled
		job.Message = fmt.Sprintf("Stopped. %d of %d questions were created.", job.Generated, job.Requested)
	case job.Generated >= job.Requested:
		job.Status = genbank.JobCompleted
		job.Message = fmt.Sprintf("All %d questions were created.", job.Generated)
	case job.Generated > 0:
		job.Status = genbank.JobPartial
		job.Message = fmt.Sprintf("%d of %d questions were created.", job.Generated, job.Requested)
	default:
		job.Status = genbank.JobFailed
		job.Message = "No question could be created."
	}
	if stopMsg != "" && job.Status != genbank.JobCompleted {
		job.Message += " " + stopMsg
	}
	job.UpdatedAt = now
	if job.Generated == 0 { // nothing to keep: do not leave an empty set behind
		_ = s.Store.DeleteSet(ctx, owner, set.ID)
		job.SetID = ""
	} else if cur, err := s.Store.GetSet(ctx, owner, set.ID); err == nil {
		cur.Counts = job.Counts
		cur.Status = map[string]string{genbank.JobCompleted: genbank.SetComplete}[job.Status]
		if cur.Status == "" {
			cur.Status = genbank.SetPartial
		}
		cur.UpdatedAt, cur.Version = now, cur.Version+1
		_ = s.Store.UpdateSet(ctx, cur)
	}
	_ = s.Store.UpdateJob(ctx, *job)
	s.Log.Info("generation finished", "job_id", job.ID, "status", job.Status, "generated", job.Generated, "requested", job.Requested, "duplicates", job.Duplicates)
}

// ---- one question ----------------------------------------------------------------------------------------------------

type generated struct {
	Text        string
	Options     map[string]string
	Correct     string
	Explanation string
	Check       map[string]any
	Model       string
	Provider    string
}

// genFailure classifies a failed attempt.
type genFailure struct {
	Code    string
	Message string
	Fatal   bool // stop the whole job (nothing else can succeed right now)
}

func (s *Service) generateOne(ctx context.Context, owner string, sel genprompt.Selection, avoid []string) (*generated, *genFailure) {
	ins, err := genprompt.Build(sel, avoid)
	if err != nil {
		return nil, &genFailure{"internal_error", "The question instruction could not be built.", true}
	}
	ctxMap := map[string]any{"class_name": sel.ClassName, "subject": sel.Subject, "chapter": sel.Chapter, "difficulty": sel.Difficulty}
	if sel.Topic != "" {
		ctxMap["topic"] = sel.Topic
	}
	params := map[string]any{"contract": "question-generate/1", "instruction": map[string]any{"system": ins.System, "user": ins.User}, "context": ctxMap}
	if len(avoid) > 0 {
		params["avoid_texts"] = truncateAvoid(avoid)
	}
	task := s.Runner.Run(ctx, owner, scheduler.Spec{Engine: GeminiEngine, Operation: "question.generate", Params: params, Timeout: s.GenerateTimeout})
	if task.Status != scheduler.Succeeded {
		return nil, classify(task)
	}
	if s.Registry != nil {
		if viol, verr := s.Registry.ValidateValue("question-generate-response.schema.json", task.Result); verr != nil || len(viol) > 0 {
			return nil, &genFailure{"invalid_ai_output", "The AI answer did not follow the question format.", false}
		}
	}
	g, ok := decodeGenerated(task.Result)
	if !ok {
		return nil, &genFailure{"invalid_ai_output", "The AI answer did not follow the question format.", false}
	}
	// The engine echoes the selection the question was written for. A question that does not belong to what Go asked for (a mix-up
	// between requests, a buggy provider adapter) is never saved.
	if !sameContext(task.Result["context"], ctxMap) {
		return nil, &genFailure{"invalid_ai_output", "The AI answer was written for a different selection and was discarded.", false}
	}
	return g, nil
}

// sameContext compares the echoed selection with the requested one. Numbers may arrive as float64 (decoded JSON), int or json.Number.
func sameContext(echo any, want map[string]any) bool {
	m, ok := echo.(map[string]any)
	if !ok || len(m) != len(want) {
		return false
	}
	for k, w := range want {
		got, present := m[k]
		if !present {
			return false
		}
		if wn, isInt := w.(int); isInt {
			if n, isNum := asInt(got); !isNum || n != wn {
				return false
			}
			continue
		}
		if got != w {
			return false
		}
	}
	return true
}

func asInt(v any) (int, bool) {
	switch n := v.(type) {
	case int:
		return n, true
	case int64:
		return int(n), true
	case float64:
		if n == float64(int(n)) {
			return int(n), true
		}
	case json.Number:
		if i, err := n.Int64(); err == nil {
			return int(i), true
		}
	}
	return 0, false
}

func truncateAvoid(in []string) []any {
	out := make([]any, 0, len(in))
	for _, a := range in {
		if len(a) > 600 {
			a = a[:600]
		}
		out = append(out, a)
	}
	if len(out) > 40 {
		out = out[len(out)-40:]
	}
	return out
}

var (
	providerTokenRe = regexp.MustCompile(`^[a-z][a-z0-9_-]{1,31}$`)
	problemTokenRe  = regexp.MustCompile(`^[a-z_]{1,40}$`)
)

// providerBrief turns the engine's per-provider findings into "gemini: quota_exhausted, openai: not_configured". Only short
// lowercase tokens are accepted, so nothing but provider names and problem categories can ever reach a teacher's screen.
func providerBrief(d map[string]any) string {
	list, _ := d["providers"].([]any)
	var parts []string
	for _, it := range list {
		m, _ := it.(map[string]any)
		p, _ := m["provider"].(string)
		pr, _ := m["problem"].(string)
		if providerTokenRe.MatchString(p) && problemTokenRe.MatchString(pr) && len(parts) < 8 {
			parts = append(parts, p+": "+pr)
		}
	}
	if len(parts) == 0 {
		return ""
	}
	return " (" + strings.Join(parts, ", ") + ")"
}

func classify(t scheduler.Task) *genFailure {
	if t.Error == nil {
		return &genFailure{"task_failed", "The question could not be generated.", false}
	}
	brief := providerBrief(t.Error.Details)
	switch t.Error.Code {
	case "quota_exhausted":
		msg := "Every configured AI provider has reached its quota or rate limit" + brief + ". Try again later."
		if v, ok := t.Error.Details["retry_after_s"]; ok {
			msg = fmt.Sprintf("Every configured AI provider has reached its quota or rate limit%s. Try again in about %v seconds.", brief, v)
		}
		return &genFailure{"quota_exhausted", msg, true}
	case "ai_not_configured":
		return &genFailure{"ai_not_configured", "No working AI provider is configured on the server" + brief + ". Check the API keys in the deployment settings.", true}
	case contracts.ErrEngineUnavailable, contracts.ErrEngineCrashed:
		return &genFailure{t.Error.Code, "The question-writing engine is not available.", false}
	case contracts.ErrEngineTimeout:
		return &genFailure{t.Error.Code, "The question-writing engine did not answer in time.", false}
	case "ai_request_rejected":
		return &genFailure{t.Error.Code, "The AI declined to write this question" + brief + ".", false}
	case "ai_bad_output":
		return &genFailure{t.Error.Code, "No AI provider returned a valid question" + brief + ".", false}
	case "ai_unavailable":
		return &genFailure{t.Error.Code, "The AI providers could not be reached or kept failing" + brief + ".", false}
	}
	return &genFailure{t.Error.Code, "The question could not be generated.", false}
}

func decodeGenerated(data map[string]any) (*generated, bool) {
	q, _ := data["question"].(map[string]any)
	if q == nil {
		return nil, false
	}
	g := &generated{Options: map[string]string{}}
	g.Text, _ = q["question_text"].(string)
	g.Correct, _ = q["correct_option"].(string)
	g.Explanation, _ = q["explanation"].(string)
	g.Model, _ = data["model"].(string)
	g.Provider, _ = data["provider"].(string)
	opts, _ := q["options"].(map[string]any)
	seen := map[string]bool{}
	for _, l := range []string{"A", "B", "C", "D"} {
		v, _ := opts[l].(string)
		v = strings.TrimSpace(v)
		k := genbank.TextKey(v)
		if v == "" || seen[k] {
			return nil, false // four non-empty, different options
		}
		seen[k] = true
		g.Options[l] = v
	}
	g.Text = strings.TrimSpace(g.Text)
	if g.Text == "" || !strings.Contains("ABCD", g.Correct) || len(g.Correct) != 1 {
		return nil, false
	}
	if c, ok := q["check"].(map[string]any); ok {
		g.Check = c
	}
	return g, true
}

// ---- verification ----------------------------------------------------------------------------------------------------

type verified struct {
	Status  string
	Final   string
	Details genbank.VerificationDetails
}

// verify sends the SAME question and proposed answer to the Rust engine and, independently, to the C++ engine, then decides.
func (s *Service) verify(ctx context.Context, owner string, g *generated) verified {
	params := verification.Params(g.Text, g.Options, g.Correct, g.Check)
	var rv, cv genbank.EngineVerdict
	var wg sync.WaitGroup
	call := func(engine string, out *genbank.EngineVerdict) {
		defer wg.Done()
		t := s.Runner.Run(ctx, owner, scheduler.Spec{Engine: engine, Operation: "answer.verify", Params: params, Timeout: s.VerifyTimeout})
		if t.Status != scheduler.Succeeded {
			code, msg := "task_failed", "the engine could not be used"
			if t.Error != nil {
				code, msg = t.Error.Code, t.Error.Message
			}
			*out = verification.Failed(engine, code, msg)
			return
		}
		if s.Registry != nil {
			if viol, err := s.Registry.ValidateValue("answer-verify-response.schema.json", t.Result); err != nil || len(viol) > 0 {
				*out = verification.Failed(engine, contracts.ErrInvalidResponse, "the answer did not follow the contract")
				return
			}
		}
		*out = verification.FromData(engine, t.Result, g.Correct)
	}
	wg.Add(2)
	go call(RustEngine, &rv)
	go call(CppEngine, &cv)
	wg.Wait()
	d := verification.Decide(rv, cv, g.Correct)
	return verified{Status: d.Status, Final: d.Final, Details: genbank.VerificationDetails{Status: d.Status, Reason: d.Reason, Rust: &rv, Cpp: &cv, Check: g.Check, CheckedAt: s.Now()}}
}

// Recount recomputes a set's counters from its questions (after generation and after every teacher review).
func Recount(ctx context.Context, st genbank.Store, owner, setID string) (genbank.Counts, error) {
	qs, _, err := st.SearchQuestions(ctx, owner, genbank.QFilter{SetID: setID, Limit: 500})
	if err != nil {
		return genbank.Counts{}, err
	}
	var c genbank.Counts
	for _, q := range qs {
		c.Total++
		if q.ReviewStatus == genbank.ReviewRejected {
			c.Rejected++
		}
		tally(&c, q.VerificationStatus)
	}
	return c, nil
}

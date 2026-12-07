package api

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"os"
	pathpkg "path"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"hybridquestionmaker/orchestrator/internal/contract"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/orchestrator"
	"hybridquestionmaker/orchestrator/internal/service"
	"hybridquestionmaker/orchestrator/internal/workspace"
)

type hfn = func(http.ResponseWriter, *http.Request, map[string]string)

func (s *Server) buildRoutes() {
	const p = "/api/v1"
	s.handle("GET", p+"/health", false, s.liveness)
	s.handle("GET", p+"/health/ready", false, s.readiness)
	s.handle("GET", p+"/internal/ping", false, s.internalPing)
	s.handle("GET", p+"/engines", true, s.engines)
	s.handle("POST", p+"/jobs", true, s.createJob)
	s.handle("GET", p+"/jobs", true, s.listJobs)
	s.handle("GET", p+"/jobs/{id}", true, s.getJob)
	s.handle("GET", p+"/jobs/{id}/result", true, s.jobResult)
	s.handle("GET", p+"/jobs/{id}/files/{ref}", true, s.jobFile)
	s.handle("POST", p+"/jobs/{id}/cancel", true, s.cancelJob)
	s.handle("POST", p+"/jobs/{id}/retry", true, s.retryJob)
	s.buildTeacherRoutes(p)
}

// ---- health -----------------------------------------------------------------------------------------

func (s *Server) liveness(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	ok(w, 200, map[string]any{"status": "ok", "service": Service, "api_version": APIVersion, "version": Version,
		"time": time.Now().UTC().Format("2006-01-02T15:04:05+00:00"), "implementation": "go"})
}

func (s *Server) readiness(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	t0 := time.Now()
	dbErr := s.store.Ping(ctx)
	dbCheck := map[string]any{"status": "ok", "code": "ok", "latency_ms": float64(time.Since(t0).Microseconds()) / 1000}
	if dbErr != nil {
		dbCheck["status"], dbCheck["code"] = "down", "unreachable"
	}
	engines := s.health.check(ctx, false)
	engOK, down := true, []string{}
	present := map[string]bool{}
	for _, e := range engines {
		present[e.Name] = true
		if e.Status != "ok" {
			engOK = false
			down = append(down, e.Name)
		}
	}
	for _, name := range s.cfg.RequiredEngines { // an engine whose manifest is missing from the image must not look "ready"
		if !present[name] {
			engOK = false
			down = append(down, name+" (not installed)")
		}
	}
	checks := map[string]any{"database": dbCheck, "database_init": map[string]any{"status": s.dbInit},
		"engines": map[string]any{"status": map[bool]string{true: "ok", false: "down"}[engOK], "count": len(engines), "down": down}}
	if dbErr == nil && engOK && !strings.HasPrefix(s.dbInit, "failed") {
		ok(w, 200, map[string]any{"status": "ready", "checks": checks})
		return
	}
	fail(w, r, 503, "dependency_unavailable", "A required dependency is not available", map[string]any{"status": "degraded", "checks": checks})
}

func (s *Server) internalPing(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	sup := r.Header.Get("X-Internal-Secret")
	if sup == "" || s.cfg.InternalSecret == "" || subtle.ConstantTimeCompare([]byte(sup), []byte(s.cfg.InternalSecret)) != 1 {
		fail(w, r, 401, "unauthorized", "Missing or invalid internal credentials", nil)
		return
	}
	ok(w, 200, map[string]any{"pong": true})
}

// ---- engines ------------------------------------------------------------------------------------------

type engineStatus struct {
	Name      string  `json:"name"`
	Status    string  `json:"status"` // ok | down | unknown
	LatencyMS float64 `json:"latency_ms,omitempty"`
	ErrorCode string  `json:"error_code,omitempty"`
	CheckedAt string  `json:"checked_at,omitempty"`
}

type engineHealth struct {
	svc  *service.Service
	mu   sync.Mutex
	at   time.Time
	last []engineStatus
}

func newEngineHealth(svc *service.Service) *engineHealth { return &engineHealth{svc: svc} }

// check pings every engine (cached for 30 s unless force). A ping is the protocol "ping" operation.
func (h *engineHealth) check(ctx context.Context, force bool) []engineStatus {
	h.mu.Lock()
	defer h.mu.Unlock()
	if !force && h.last != nil && time.Since(h.at) < 30*time.Second {
		return append([]engineStatus(nil), h.last...)
	}
	engines := h.svc.Manager().Registry().List()
	out := make([]engineStatus, len(engines))
	var wg sync.WaitGroup
	for i, e := range engines {
		wg.Add(1)
		i, e := i, e // explicit capture (safe across Go versions)
		go func() {
			defer wg.Done()
			t0 := time.Now()
			cctx, cancel := context.WithTimeout(ctx, 15*time.Second)
			defer cancel()
			res := h.svc.Manager().Exec(cctx, "health-check", orchestrator.Spec{Engine: e.Name, Operation: "ping", TimeoutMS: 10000}, orchestrator.Hooks{})
			st := engineStatus{Name: e.Name, Status: "ok", LatencyMS: float64(time.Since(t0).Microseconds()) / 1000, CheckedAt: jobs.Now()}
			if res.Err != nil || res.Cancel {
				st.Status, st.LatencyMS = "down", 0
				st.ErrorCode = "engine_unavailable"
				if res.Err != nil {
					st.ErrorCode = res.Err.Code
				}
			}
			out[i] = st
		}()
	}
	wg.Wait()
	// Dedupe by name (should never happen; Registry forbids duplicates) so the UI never shows the list twice.
	seen := map[string]bool{}
	deduped := make([]engineStatus, 0, len(out))
	for _, st := range out {
		if st.Name == "" || seen[st.Name] {
			continue
		}
		seen[st.Name] = true
		deduped = append(deduped, st)
	}
	h.last, h.at = deduped, time.Now()
	return append([]engineStatus(nil), deduped...)
}

func (s *Server) engines(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	check := r.URL.Query().Get("check") == "true" || r.URL.Query().Get("check") == "1"
	var statuses []engineStatus
	if check {
		statuses = s.health.check(r.Context(), false)
	} else {
		s.health.mu.Lock()
		statuses = append([]engineStatus(nil), s.health.last...)
		s.health.mu.Unlock()
	}
	by := map[string]engineStatus{}
	for _, st := range statuses {
		by[st.Name] = st
	}
	type engineView struct {
		Name              string   `json:"name"`
		Version           string   `json:"version"`
		Language          string   `json:"language"`
		ProtocolVersion   string   `json:"protocol_version"`
		Operations        []string `json:"operations"`
		PlannedOperations []string `json:"planned_operations"`
		MaxConcurrency    int      `json:"max_concurrency"`
		TimeoutMS         int      `json:"timeout_ms"`
		Status            string   `json:"status"`
		LatencyMS         float64  `json:"latency_ms,omitempty"`
		ErrorCode         string   `json:"error_code,omitempty"`
		CheckedAt         string   `json:"checked_at,omitempty"`
	}
	var list []engineView
	seenEng := map[string]bool{}
	for _, e := range s.svc.Manager().Registry().List() { // command, env and paths are never exposed
		if e.Name == "" || seenEng[e.Name] {
			continue
		}
		seenEng[e.Name] = true
		v := engineView{e.Name, e.Version, e.Language, e.ProtocolVersion, e.Operations, e.PlannedOperations, e.MaxConcurrency, e.TimeoutMS, "unknown", 0, "", ""}
		if v.PlannedOperations == nil {
			v.PlannedOperations = []string{}
		}
		if st, found := by[e.Name]; found {
			v.Status, v.LatencyMS, v.ErrorCode, v.CheckedAt = st.Status, st.LatencyMS, st.ErrorCode, st.CheckedAt
		}
		list = append(list, v)
	}
	ok(w, 200, map[string]any{"engines": list, "pipelines": []map[string]any{
		{"name": service.PipelineAuto, "description": "Normal PDFs are extracted directly; scanned pages are routed to OCR automatically"},
		{"name": service.PipelineNormalPDF, "description": "Pipeline A: PDF extraction only (no OCR)"},
		{"name": service.PipelineScannedPDF, "description": "Pipeline B: page images -> image processing -> OCR for every selected page"},
		{"name": service.PipelineImage, "description": "Pipeline C: image processing -> OCR"},
		{"name": service.PipelineAI, "description": "Pipeline D: AI understanding and a configured AI operation on structured content or text"},
	}})
}

// ---- jobs ---------------------------------------------------------------------------------------------------

type refView struct {
	ID        string `json:"id"`
	Kind      string `json:"kind"`
	MediaType string `json:"media_type,omitempty"`
	SizeBytes int64  `json:"size_bytes,omitempty"`
	Page      int    `json:"page,omitempty"`
	URL       string `json:"url"`
}

type jobView struct {
	jobs.Job
	OutputRefs      []refView `json:"output_refs,omitempty"`
	ResultAvailable bool      `json:"result_available"`
}

func view(j jobs.Job) jobView {
	v := jobView{Job: j, ResultAvailable: j.ResultPath != "" || j.Result != nil}
	for _, o := range j.OutputRefs {
		v.OutputRefs = append(v.OutputRefs, refView{o.ID, o.Kind, o.MediaType, o.SizeBytes, o.Page, "/api/v1/jobs/" + j.JobID + "/files/" + o.ID})
	}
	return v
}

// loadJob returns the job if the caller may see it. Foreign jobs look exactly like missing ones.
func (s *Server) loadJob(w http.ResponseWriter, r *http.Request, id string) (jobs.Job, bool) {
	p := principalOf(r)
	if !workspace.ValidJobID(id) {
		fail(w, r, 404, "not_found", "Job not found", nil)
		return jobs.Job{}, false
	}
	j, err := s.store.Get(r.Context(), id)
	if errors.Is(err, jobs.ErrNotFound) || (err == nil && j.Owner != p.Name) {
		fail(w, r, 404, "not_found", "Job not found", nil)
		return jobs.Job{}, false
	}
	if err != nil {
		s.log.Error("job lookup failed", "request_id", requestID(r), "error", err.Error())
		fail(w, r, 503, "dependency_unavailable", "The job store is not available", nil)
		return jobs.Job{}, false
	}
	return j, true
}

func (s *Server) getJob(w http.ResponseWriter, r *http.Request, v map[string]string) {
	if j, found := s.loadJob(w, r, v["id"]); found {
		ok(w, 200, view(j))
	}
}

func (s *Server) listJobs(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	limit := 50
	if q := r.URL.Query().Get("limit"); q != "" {
		n, err := strconv.Atoi(q)
		if err != nil || n < 1 || n > 100 {
			fail(w, r, 400, "bad_request", "limit must be between 1 and 100", nil)
			return
		}
		limit = n
	}
	p := principalOf(r)
	list, err := s.store.List(r.Context(), p.Name, false, limit)
	if err != nil {
		fail(w, r, 503, "dependency_unavailable", "The job store is not available", nil)
		return
	}
	out := make([]jobView, 0, len(list))
	for _, j := range list {
		j.Progress = trimProgress(j.Progress)
		out = append(out, view(j))
	}
	ok(w, 200, map[string]any{"jobs": out, "count": len(out)})
}

func trimProgress(p *jobs.Progress) *jobs.Progress {
	if p == nil {
		return nil
	}
	return &jobs.Progress{Percent: p.Percent, Stage: p.Stage}
}

type createBody struct {
	Engine    string          `json:"engine"`
	Operation string          `json:"operation"`
	Input     *contract.Input `json:"input"`
	TimeoutMS int             `json:"timeout_ms"`
	Pipeline  string          `json:"pipeline"`
	Options   map[string]any  `json:"options"`
}

func (s *Server) createJob(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	p := principalOf(r)
	if okRate, retry := s.limiter.Allow(p.Name); !okRate {
		w.Header().Set("Retry-After", strconv.Itoa(int(retry.Seconds())+1))
		fail(w, r, 429, "too_many_requests", "Too many job requests; slow down", nil)
		return
	}
	mt, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	switch mt {
	case "application/json":
		s.createFromJSON(w, r, p)
	case "multipart/form-data":
		s.createFromUpload(w, r, p)
	default:
		fail(w, r, 415, "unsupported_media_type", "Use application/json or multipart/form-data", nil)
	}
}

func (s *Server) accepted(w http.ResponseWriter, j jobs.Job) {
	w.Header().Set("Location", "/api/v1/jobs/"+j.JobID)
	ok(w, 202, view(j))
}

func (s *Server) createFromJSON(w http.ResponseWriter, r *http.Request, p Principal) {
	r.Body = http.MaxBytesReader(w, r.Body, 1<<20)
	dec := json.NewDecoder(r.Body)
	dec.DisallowUnknownFields()
	var b createBody
	if err := dec.Decode(&b); err != nil {
		var mbe *http.MaxBytesError
		if errors.As(err, &mbe) {
			fail(w, r, 413, "payload_too_large", "JSON body is larger than 1 MiB (upload files with multipart/form-data)", nil)
			return
		}
		fail(w, r, 400, "invalid_request", "Request body is not valid JSON for this endpoint", nil)
		return
	}
	if b.Pipeline != "" || b.Engine == "" {
		s.createAIJob(w, r, p, b)
		return
	}
	mgr := s.svc.Manager()
	if err := mgr.Check(b.Engine, b.Operation); err != nil {
		code := "unknown_engine"
		if errors.Is(err, orchestrator.ErrUnsupportedOperation) {
			code = "unsupported_operation"
		}
		fail(w, r, 400, code, err.Error(), nil)
		return
	}
	if b.TimeoutMS < 0 || b.TimeoutMS > 600000 {
		fail(w, r, 400, "invalid_request", "timeout_ms must be between 0 and 600000", nil)
		return
	}
	in := b.Input
	if in == nil {
		in = &contract.Input{}
	}
	job := jobs.NewJob(b.Engine, b.Operation, p.Name)
	for i := range in.Refs { // clients may only reference inline data or files of jobs they own
		ref := &in.Refs[i]
		switch ref.Kind {
		case "inline":
			if len(ref.Data) > 1<<20 {
				fail(w, r, 413, "payload_too_large", "inline data is too large", nil)
				return
			}
		case "file":
			if !s.mayUsePath(r, p, ref.Path) {
				fail(w, r, 403, "forbidden", "File references must point to your own job files", nil)
				return
			}
		default:
			fail(w, r, 400, "invalid_request", "Only inline and file references are accepted", nil)
			return
		}
		if ref.ID == "" {
			ref.ID = "in" + strconv.Itoa(i+1)
		}
	}
	if in.Params == nil {
		in.Params = map[string]any{}
	}
	in.Params["output_dir"] = workspace.JobRel(job.JobID) + "/out" // always inside the new job's own folder
	job.Progress = &jobs.Progress{Percent: 0, Stage: "queued"}
	job, err := s.store.Create(r.Context(), job)
	if err != nil {
		fail(w, r, 503, "dependency_unavailable", "The job store is not available", nil)
		return
	}
	s.svc.SubmitSingle(job, orchestrator.Spec{Engine: b.Engine, Operation: b.Operation, Input: in, TimeoutMS: b.TimeoutMS, Owner: p.Name})
	s.accepted(w, job)
}

// mayUsePath: a file ref is accepted only for jobs/<job_id>/... of a job the caller owns (admins: any job).
func (s *Server) mayUsePath(r *http.Request, p Principal, path string) bool {
	if path == "" || strings.ContainsAny(path, "\\\x00") || pathpkg.Clean(path) != path { // no "..", "//", "." or backslashes
		return false
	}
	parts := strings.Split(path, "/")
	if len(parts) < 3 || parts[0] != "jobs" || !workspace.ValidJobID(parts[1]) {
		return false
	}
	if _, err := s.svc.Workspace().Abs(path); err != nil {
		return false
	}
	j, err := s.store.Get(r.Context(), parts[1])
	return err == nil && j.Owner == p.Name
}

func (s *Server) createAIJob(w http.ResponseWriter, r *http.Request, p Principal, b createBody) {
	if b.Pipeline != service.PipelineAI {
		fail(w, r, 400, "invalid_request", "JSON jobs need {engine, operation, input}, or pipeline \"ai\" with options (use multipart for files)", nil)
		return
	}
	if b.Options == nil {
		b.Options = map[string]any{}
	}
	b.Options["pipeline"] = service.PipelineAI
	opts, err := service.ParseOptions(b.Options, false)
	if err != nil {
		fail(w, r, 400, "invalid_options", err.Error(), nil)
		return
	}
	contentPath := ""
	if opts.ContentJobID != "" {
		src, found := s.loadJob(w, r, opts.ContentJobID)
		if !found {
			return
		}
		if src.ResultPath == "" {
			fail(w, r, 409, "not_ready", "That job has no structured content (yet)", nil)
			return
		}
		contentPath = src.ResultPath
	}
	job := jobs.NewJob("orchestrator", "pipeline", p.Name)
	job.Pipeline, job.Options = service.PipelineAI, opts.Map()
	job.Progress = &jobs.Progress{Percent: 0, Stage: "queued"}
	job, err = s.store.Create(r.Context(), job)
	if err != nil {
		fail(w, r, 503, "dependency_unavailable", "The job store is not available", nil)
		return
	}
	s.svc.SubmitPipeline(job, opts, contentPath)
	s.accepted(w, job)
}

func (s *Server) createFromUpload(w http.ResponseWriter, r *http.Request, p Principal) {
	r.Body = http.MaxBytesReader(w, r.Body, s.cfg.MaxTotalBytes+(1<<20))
	mr, err := r.MultipartReader()
	if err != nil {
		fail(w, r, 400, "invalid_request", "Malformed multipart body", nil)
		return
	}
	job := jobs.NewJob("orchestrator", "pipeline", p.Name)
	var files []jobs.FileInfo
	var optRaw string
	cleanup := func() { _ = s.svc.Workspace().RemoveJob(job.JobID) }
	for {
		part, err := mr.NextPart()
		if err == io.EOF {
			break
		}
		if err != nil {
			cleanup()
			var mbe *http.MaxBytesError
			if errors.As(err, &mbe) {
				fail(w, r, 413, "payload_too_large", "The upload is too large", nil)
			} else {
				fail(w, r, 400, "invalid_request", "Malformed multipart body", nil)
			}
			return
		}
		switch part.FormName() {
		case "options":
			b, _ := io.ReadAll(io.LimitReader(part, 64<<10))
			optRaw = string(b)
		case "files", "file":
			if len(files) >= s.cfg.MaxFiles {
				cleanup()
				fail(w, r, 400, "too_many_files", "At most "+strconv.Itoa(s.cfg.MaxFiles)+" files per job", nil)
				return
			}
			fi, err := s.svc.Workspace().SaveUpload(job.JobID, len(files), part.FileName(), part, s.cfg.MaxFileBytes)
			if err != nil {
				cleanup()
				var mbe *http.MaxBytesError
				switch {
				case errors.Is(err, workspace.ErrUnsupportedType):
					fail(w, r, 415, "unsupported_file_type", DisplayErr(part.FileName(), err), nil)
				case errors.Is(err, workspace.ErrTooLarge), errors.As(err, &mbe):
					fail(w, r, 413, "payload_too_large", "A file is larger than the "+strconv.Itoa(int(s.cfg.MaxFileBytes>>20))+" MB limit", nil)
				case errors.Is(err, workspace.ErrEmptyFile):
					fail(w, r, 400, "empty_file", DisplayErr(part.FileName(), err), nil)
				default:
					s.log.Error("upload failed", "request_id", requestID(r), "error", err.Error())
					fail(w, r, 500, "internal_error", "The upload could not be stored", nil)
				}
				return
			}
			files = append(files, fi)
		}
		_ = part.Close()
	}
	if len(files) == 0 {
		cleanup()
		fail(w, r, 400, "no_files", "Attach at least one PDF or image in the \"files\" field", nil)
		return
	}
	var raw map[string]any
	if strings.TrimSpace(optRaw) != "" {
		if err := json.Unmarshal([]byte(optRaw), &raw); err != nil {
			cleanup()
			fail(w, r, 400, "invalid_options", "options must be a JSON object", nil)
			return
		}
	}
	opts, err := service.ParseOptions(raw, true)
	if err == nil {
		err = checkPipelineFiles(opts.Pipeline, files)
	}
	if err != nil {
		cleanup()
		fail(w, r, 400, "invalid_options", err.Error(), nil)
		return
	}
	job.Pipeline, job.Files, job.Options = opts.Pipeline, files, opts.Map()
	job.Progress = &jobs.Progress{Percent: 0, Stage: "queued"}
	job, err = s.store.Create(r.Context(), job)
	if err != nil {
		cleanup()
		fail(w, r, 503, "dependency_unavailable", "The job store is not available", nil)
		return
	}
	s.svc.SubmitPipeline(job, opts, "")
	s.accepted(w, job)
}

// DisplayErr builds a client-safe message naming the offending file.
func DisplayErr(name string, err error) string {
	return workspace.DisplayName(name) + ": " + err.Error()
}

func checkPipelineFiles(pipeline string, files []jobs.FileInfo) error {
	for _, f := range files {
		switch {
		case (pipeline == service.PipelineNormalPDF || pipeline == service.PipelineScannedPDF) && f.Kind != "pdf":
			return errors.New("this pipeline accepts PDF files only")
		case pipeline == service.PipelineImage && f.Kind != "image":
			return errors.New("the image pipeline accepts images only")
		}
	}
	return nil
}

func (s *Server) jobResult(w http.ResponseWriter, r *http.Request, v map[string]string) {
	j, found := s.loadJob(w, r, v["id"])
	if !found {
		return
	}
	if !j.Status.Terminal() {
		fail(w, r, 409, "not_ready", "The job has not finished", map[string]any{"status": j.Status})
		return
	}
	if j.ResultPath == "" {
		if j.Result != nil {
			ok(w, 200, j.Result)
			return
		}
		fail(w, r, 404, "no_result", "This job produced no result", map[string]any{"status": j.Status})
		return
	}
	abs, err := s.svc.Workspace().Abs(j.ResultPath)
	if err != nil {
		fail(w, r, 404, "no_result", "The result is no longer available", nil)
		return
	}
	b, err := os.ReadFile(abs)
	if err != nil {
		fail(w, r, 404, "no_result", "The result is no longer available (expired)", nil)
		return
	}
	ok(w, 200, json.RawMessage(b))
}

func (s *Server) jobFile(w http.ResponseWriter, r *http.Request, v map[string]string) {
	j, found := s.loadJob(w, r, v["id"])
	if !found {
		return
	}
	for _, o := range j.OutputRefs { // only files the pipeline registered as outputs can be downloaded
		if o.ID != v["ref"] {
			continue
		}
		abs, err := s.svc.Workspace().Abs(o.Path)
		if err != nil {
			break
		}
		f, err := os.Open(abs)
		if err != nil {
			fail(w, r, 404, "not_found", "The file is no longer available", nil)
			return
		}
		defer f.Close()
		st, err := f.Stat()
		if err != nil || st.IsDir() {
			break
		}
		media := o.MediaType
		if media == "" {
			media = "application/octet-stream"
		}
		w.Header().Set("Content-Type", media)
		w.Header().Set("Content-Disposition", mime.FormatMediaType("inline", map[string]string{"filename": filepath.Base(o.ID) + filepath.Ext(abs)}))
		http.ServeContent(w, r, "", st.ModTime(), f)
		return
	}
	fail(w, r, 404, "not_found", "File not found", nil)
}

func (s *Server) cancelJob(w http.ResponseWriter, r *http.Request, v map[string]string) {
	j, found := s.loadJob(w, r, v["id"])
	if !found {
		return
	}
	if j.Status.Terminal() {
		ok(w, 200, view(j))
		return
	}
	j, err := s.svc.Cancel(r.Context(), j.JobID)
	if err != nil {
		fail(w, r, 503, "dependency_unavailable", "The job store is not available", nil)
		return
	}
	ok(w, 202, view(j))
}

func (s *Server) retryJob(w http.ResponseWriter, r *http.Request, v map[string]string) {
	p := principalOf(r)
	if okRate, retry := s.limiter.Allow(p.Name); !okRate {
		w.Header().Set("Retry-After", strconv.Itoa(int(retry.Seconds())+1))
		fail(w, r, 429, "too_many_requests", "Too many job requests; slow down", nil)
		return
	}
	old, found := s.loadJob(w, r, v["id"])
	if !found {
		return
	}
	if !old.Status.Terminal() || old.Status == jobs.Succeeded {
		fail(w, r, 409, "not_retryable", "Only failed or cancelled jobs can be retried", map[string]any{"status": old.Status})
		return
	}
	if old.Pipeline == "" || (len(old.Files) == 0 && old.Pipeline != service.PipelineAI) {
		fail(w, r, 409, "not_retryable", "This kind of job cannot be retried; submit it again", nil)
		return
	}
	// Rebuild a clean options map from the stored job so re-parse does not fail on BSON type
	// drift (int vs float) or extra keys that Map() may have written in earlier versions.
	cleanOpts := service.NormalizeStoredOptions(old.Options)
	opts, err := service.ParseOptions(cleanOpts, len(old.Files) > 0)
	if err != nil {
		fail(w, r, 409, "not_retryable", "The original options cannot be replayed; submit the job again", nil)
		return
	}
	job := jobs.NewJob("orchestrator", "pipeline", p.Name)
	job.Pipeline, job.Options, job.RetryOf = old.Pipeline, old.Options, old.JobID
	contentPath := ""
	if len(old.Files) > 0 {
		files, err := s.svc.Workspace().CopyUploads(old.Files, job.JobID)
		if err != nil {
			_ = s.svc.Workspace().RemoveJob(job.JobID)
			fail(w, r, 410, "gone", "The original upload is no longer available; upload the file again", nil)
			return
		}
		job.Files = files
	} else if opts.ContentJobID != "" {
		src, err := s.store.Get(r.Context(), opts.ContentJobID)
		if err != nil || src.ResultPath == "" || src.Owner != p.Name {
			fail(w, r, 410, "gone", "The source content is no longer available", nil)
			return
		}
		contentPath = src.ResultPath
	}
	job.Progress = &jobs.Progress{Percent: 0, Stage: "queued"}
	job, err = s.store.Create(r.Context(), job)
	if err != nil {
		_ = s.svc.Workspace().RemoveJob(job.JobID)
		fail(w, r, 503, "dependency_unavailable", "The job store is not available", nil)
		return
	}
	s.svc.SubmitPipeline(job, opts, contentPath)
	s.accepted(w, job)
}

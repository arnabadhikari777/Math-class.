// Package api is the HTTP layer of the Go orchestrator (/api/v1). It authenticates callers, answers health and status
// questions, exposes the engine/task diagnostics and serves the Question Bank that the Math Class "Hybrid Question Bank"
// page uses. It never talks to an engine directly: tasks go through the Scheduler, lifecycle through the Engine Manager.
package api

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"log/slog"
	"net/http"
	"regexp"
	"runtime/debug"
	"strings"
	"time"

	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/curriculum"
	"hybridquestionmaker/orchestrator/internal/database"
	"hybridquestionmaker/orchestrator/internal/engine_manager"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/qsets"
	"hybridquestionmaker/orchestrator/internal/questionbank"
	"hybridquestionmaker/orchestrator/internal/scheduler"
	"hybridquestionmaker/orchestrator/internal/security"
)

const (
	APIVersion = "v1"
	Version    = "1.0.0-phase1"
	Service    = "hybrid-question-maker"
	Phase      = 2
)

var requestIDRe = regexp.MustCompile(`^[A-Za-z0-9._-]{8,64}$`)

type ctxKey int

const (
	keyRequestID ctxKey = iota
	keyPrincipal
)

// Principal is whoever is calling. There is no admin role: the Math Class teacher is the only operator, and everyone sees
// only their own data.
type Principal struct {
	Name        string // owner key: the teacher id from sign-in, or the API key name
	DisplayName string
}

// Deps is everything the HTTP layer needs. DB is nil in development memory mode.
type Deps struct {
	Cfg       config.Config
	Log       *slog.Logger
	DB        *database.DB
	DBInit    string // result of safe initialisation, shown on /health/ready
	Questions questionbank.Store
	Nonces    auth.NonceStore
	Manager   *engine_manager.Manager
	Scheduler *scheduler.Scheduler
	Contracts *contracts.Registry

	// Phase 2 services (nil in tests that do not need them: the endpoints then answer 503)
	Curriculum *curriculum.Service
	Generation *generation.Service
	Sets       *qsets.Service
}

type Server struct {
	Deps
	origins *security.CORS
	keys    []keyHash
	limiter *security.Limiter
	routes  []route
	started time.Time
}

type keyHash struct {
	sum  [32]byte
	name string
}

func New(d Deps) *Server {
	s := &Server{Deps: d, origins: security.NewCORS(d.Cfg.AllowedOrigins), limiter: security.NewLimiter(d.Cfg.RatePerMinute, time.Minute), started: time.Now()}
	for _, k := range d.Cfg.APIKeys {
		s.keys = append(s.keys, keyHash{sha256.Sum256([]byte(k.Key)), k.Name})
	}
	if s.Nonces == nil {
		s.Nonces = auth.NewMemoryNonces()
	}
	s.buildRoutes()
	return s
}

func (s *Server) buildRoutes() {
	const p = "/api/v1"
	s.handle("GET", p+"/health", false, s.liveness)
	s.handle("GET", p+"/health/ready", false, s.readiness)
	s.handle("GET", p+"/internal/ping", false, s.internalPing)
	s.handle("GET", p+"/system/status", true, s.systemStatus)
	s.handle("GET", p+"/engines", true, s.listEngines)
	s.handle("POST", p+"/engines/{name}/health", true, s.checkEngine)
	s.handle("POST", p+"/tasks", true, s.submitTask)
	s.handle("GET", p+"/tasks", true, s.listTasks)
	s.handle("GET", p+"/tasks/{id}", true, s.getTask)
	s.buildBankRoutes(p)
	s.buildPhase2Routes(p)
}

// ---- envelope ---------------------------------------------------------------------------------------

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	enc := json.NewEncoder(w)
	enc.SetEscapeHTML(false)
	_ = enc.Encode(v)
}

func ok(w http.ResponseWriter, status int, data any) {
	writeJSON(w, status, map[string]any{"ok": true, "data": data})
}

func fail(w http.ResponseWriter, r *http.Request, status int, code, message string, data any) {
	body := map[string]any{"ok": false, "error": map[string]any{"code": code, "message": message, "request_id": requestID(r)}}
	if data != nil {
		body["data"] = data
	}
	writeJSON(w, status, body)
}

func requestID(r *http.Request) string {
	v, _ := r.Context().Value(keyRequestID).(string)
	return v
}

func principalOf(r *http.Request) Principal {
	p, _ := r.Context().Value(keyPrincipal).(Principal)
	return p
}

// ---- router ------------------------------------------------------------------------------------------

type route struct {
	method string
	parts  []string
	auth   bool
	h      func(http.ResponseWriter, *http.Request, map[string]string)
}

func (s *Server) handle(method, pattern string, auth bool, h func(http.ResponseWriter, *http.Request, map[string]string)) {
	s.routes = append(s.routes, route{method, strings.Split(strings.Trim(pattern, "/"), "/"), auth, h})
}

func match(parts []string, path string) (map[string]string, bool) {
	segs := strings.Split(strings.Trim(path, "/"), "/")
	if len(segs) != len(parts) {
		return nil, false
	}
	vars := map[string]string{}
	for i, p := range parts {
		if strings.HasPrefix(p, "{") {
			if segs[i] == "" {
				return nil, false
			}
			vars[p[1:len(p)-1]] = segs[i]
		} else if p != segs[i] {
			return nil, false
		}
	}
	return vars, true
}

type statusWriter struct {
	http.ResponseWriter
	status int
	bytes  int64
}

func (w *statusWriter) WriteHeader(c int) { w.status = c; w.ResponseWriter.WriteHeader(c) }
func (w *statusWriter) Write(b []byte) (int, error) {
	if w.status == 0 {
		w.status = 200
	}
	n, err := w.ResponseWriter.Write(b)
	w.bytes += int64(n)
	return n, err
}

func newRequestID() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// ServeHTTP: request id -> headers/CORS -> preflight -> routing -> auth -> handler, with panic recovery and logging.
func (s *Server) ServeHTTP(rw http.ResponseWriter, r *http.Request) {
	started := time.Now()
	rid := r.Header.Get("X-Request-ID")
	if !requestIDRe.MatchString(rid) {
		rid = newRequestID()
	}
	r = r.WithContext(context.WithValue(r.Context(), keyRequestID, rid))
	w := &statusWriter{ResponseWriter: rw}
	security.SetBaseHeaders(w.Header(), rid, APIVersion)
	api := strings.HasPrefix(r.URL.Path, "/api/")
	if api {
		s.origins.Apply(w.Header(), r.Header.Get("Origin"))
	}
	var principal string
	defer func() {
		if p := recover(); p != nil {
			s.Log.Error("panic in handler", "request_id", rid, "panic", p, "stack", string(debug.Stack()))
			if w.status == 0 {
				fail(w, r, 500, "internal_error", "Internal server error", nil)
			}
		}
		if w.status == 0 {
			w.status = 200
		}
		s.Log.Info("request", "request_id", rid, "method", r.Method, "path", r.URL.Path, "status", w.status,
			"duration_ms", float64(time.Since(started).Microseconds())/1000, "bytes", w.bytes, "principal", principal)
	}()

	if r.Method == http.MethodOptions && api { // CORS preflight answered before routing
		w.WriteHeader(204)
		return
	}
	var allowed []string
	for i := range s.routes {
		rt := &s.routes[i]
		vars, okm := match(rt.parts, r.URL.Path)
		if !okm {
			continue
		}
		if rt.method != r.Method {
			allowed = append(allowed, rt.method)
			continue
		}
		if rt.auth {
			p, okAuth := s.authenticate(r)
			if !okAuth {
				w.Header().Set("WWW-Authenticate", `Bearer realm="hybrid-question-maker"`)
				fail(w, r, 401, "unauthorized", "Missing or invalid credentials", nil)
				return
			}
			principal = p.Name
			r = r.WithContext(context.WithValue(r.Context(), keyPrincipal, p))
		}
		rt.h(w, r, vars)
		return
	}
	if len(allowed) > 0 {
		w.Header().Set("Allow", strings.Join(allowed, ", "))
		fail(w, r, 405, "method_not_allowed", "Method Not Allowed", nil)
		return
	}
	fail(w, r, 404, "not_found", "Not Found", nil)
}

// ---- authentication -----------------------------------------------------------------------------------

func (s *Server) authenticate(r *http.Request) (Principal, bool) {
	if s.Cfg.AuthDisabled {
		return Principal{Name: "dev", DisplayName: "Development"}, true
	}
	tok := ""
	if a := r.Header.Get("Authorization"); strings.HasPrefix(a, "Bearer ") {
		tok = strings.TrimSpace(a[7:])
	} else if k := r.Header.Get("X-API-Key"); k != "" {
		tok = strings.TrimSpace(k)
	}
	if tok == "" {
		return Principal{}, false
	}
	if strings.HasPrefix(tok, "eyJ") && strings.Count(tok, ".") == 2 { // a signed session token from Math Class sign-in
		if len(s.Cfg.SessionSecret) == 0 {
			return Principal{}, false
		}
		c, err := auth.Verify([]byte(s.Cfg.SessionSecret), tok, time.Now(), auth.Want{Issuer: sessionIssuer, Audience: sessionAudience, Typ: auth.TypSession})
		if err != nil {
			return Principal{}, false
		}
		return Principal{Name: c.Sub, DisplayName: c.Name}, true
	}
	sum := sha256.Sum256([]byte(tok))
	var found *keyHash
	for i := range s.keys { // compare against every key: timing does not reveal which one matched
		if subtle.ConstantTimeCompare(sum[:], s.keys[i].sum[:]) == 1 {
			found = &s.keys[i]
		}
	}
	if found == nil {
		return Principal{}, false
	}
	return Principal{Name: found.name, DisplayName: found.name}, true
}

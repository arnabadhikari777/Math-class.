// Package api is the HTTP layer of the Go orchestrator: same /api/v1 contract, envelopes, headers and CORS as the
// Flask compatibility backend, plus authentication, uploads, jobs and engine discovery.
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
	"sync"
	"time"

	"hybridquestionmaker/orchestrator/internal/auth"
	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/jobs"
	"hybridquestionmaker/orchestrator/internal/service"
)

const (
	APIVersion = "v1"
	Version    = "0.2.0"
	Service    = "hybrid-question-maker"
)

var requestIDRe = regexp.MustCompile(`^[A-Za-z0-9._-]{8,64}$`)

type ctxKey int

const (
	keyRequestID ctxKey = iota
	keyPrincipal
)

// Principal is whoever is calling. There is no admin role: the teacher is the only operator, and everyone sees only their own data.
type Principal struct {
	Name        string // owner key: the teacher id from sign-in, or the API key name
	DisplayName string
}

type Server struct {
	cfg     config.Config
	store   jobs.Store
	svc     *service.Service
	log     *slog.Logger
	origins map[string]bool
	keys    []keyHash
	limiter *limiter
	health  *engineHealth
	dbInit  string
	routes  []route
	nonces  auth.NonceStore
}

type keyHash struct {
	sum  [32]byte
	name string
}

func New(cfg config.Config, store jobs.Store, svc *service.Service, log *slog.Logger, dbInit string) *Server {
	s := &Server{cfg: cfg, store: store, svc: svc, log: log, origins: map[string]bool{}, limiter: newLimiter(cfg.RatePerMinute, time.Minute), dbInit: dbInit}
	for _, o := range cfg.AllowedOrigins {
		s.origins[o] = true
	}
	for _, k := range cfg.APIKeys {
		s.keys = append(s.keys, keyHash{sha256.Sum256([]byte(k.Key)), k.Name})
	}
	s.health = newEngineHealth(svc)
	s.nonces = auth.NewMemoryNonces()
	s.buildRoutes()
	return s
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
	if v, _ := r.Context().Value(keyRequestID).(string); v != "" {
		return v
	}
	return ""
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
func (w *statusWriter) Flush() {
	if f, ok := w.ResponseWriter.(http.Flusher); ok {
		f.Flush()
	}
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
	h := w.Header()
	h.Set("X-Request-ID", rid)
	h.Set("X-API-Version", APIVersion)
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("Cache-Control", "no-store")
	api := strings.HasPrefix(r.URL.Path, "/api/")
	if origin := r.Header.Get("Origin"); origin != "" && api && (s.origins["*"] || s.origins[origin]) {
		h.Set("Access-Control-Allow-Origin", origin)
		h.Set("Vary", "Origin")
		h.Set("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key, X-Request-ID")
		h.Set("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
		h.Set("Access-Control-Expose-Headers", "X-Request-ID, X-API-Version, Location")
		h.Set("Access-Control-Max-Age", "600")
	}
	var principal string
	defer func() {
		if p := recover(); p != nil {
			s.log.Error("panic in handler", "request_id", rid, "panic", p, "stack", string(debug.Stack()))
			if w.status == 0 {
				fail(w, r, 500, "internal_error", "Internal server error", nil)
			}
		}
		if w.status == 0 {
			w.status = 200
		}
		s.log.Info("request", "request_id", rid, "method", r.Method, "path", r.URL.Path, "status", w.status,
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
	if s.cfg.AuthDisabled {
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
		if len(s.cfg.SessionSecret) == 0 {
			return Principal{}, false
		}
		c, err := auth.Verify([]byte(s.cfg.SessionSecret), tok, time.Now(), auth.Want{Issuer: sessionIssuer, Audience: sessionAudience, Typ: auth.TypSession})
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

// ---- rate limiting ----------------------------------------------------------------------------------

type limiter struct {
	mu     sync.Mutex
	max    int
	window time.Duration
	hits   map[string][]time.Time
}

func newLimiter(max int, window time.Duration) *limiter {
	return &limiter{max: max, window: window, hits: map[string][]time.Time{}}
}

// Allow reports whether the key may proceed; retry is the wait before the next allowed request.
func (l *limiter) Allow(key string) (bool, time.Duration) {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := time.Now()
	cut := now.Add(-l.window)
	h := l.hits[key][:0]
	for _, t := range l.hits[key] {
		if t.After(cut) {
			h = append(h, t)
		}
	}
	if len(h) >= l.max {
		l.hits[key] = h
		return false, h[0].Add(l.window).Sub(now)
	}
	l.hits[key] = append(h, now)
	return true, 0
}

// SetNonceStore replaces the in-memory single-use store (production uses MongoDB so single use survives restarts).
func (s *Server) SetNonceStore(n auth.NonceStore) { s.nonces = n }

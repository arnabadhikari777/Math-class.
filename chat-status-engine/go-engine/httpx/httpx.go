// Package httpx holds the small HTTP helpers shared by the Go functions:
// CORS allow-list, JSON envelope, body-size limit and an in-memory rate limiter.
package httpx

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"sync"
	"time"

	"github.com/arnab-math-class/chat-status-engine/go-engine/config"
)

// ---- CORS: exact allow-list, never "*", never credentials (the browser sends a Bearer header, not cookies) ----
// Returns false when the request was fully handled (preflight or forbidden origin).
func CORS(w http.ResponseWriter, r *http.Request, cfg *config.Config) bool {
	origin := r.Header.Get("Origin")
	w.Header().Add("Vary", "Origin")
	if origin != "" {
		if !cfg.OriginAllowed(origin) {
			if r.Method == http.MethodOptions {
				w.WriteHeader(http.StatusForbidden)
				return false
			}
			Error(w, http.StatusForbidden, "origin_not_allowed", "This origin is not allowed.")
			return false
		}
		w.Header().Set("Access-Control-Allow-Origin", origin)
		w.Header().Set("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
		w.Header().Set("Access-Control-Allow-Headers", "Authorization, Content-Type")
		w.Header().Set("Access-Control-Max-Age", "600")
	}
	if r.Method == http.MethodOptions {
		w.WriteHeader(http.StatusNoContent)
		return false
	}
	return true
}

func baseHeaders(w http.ResponseWriter) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
}

// OK writes {"ok":true,"data":...}.
func OK(w http.ResponseWriter, data interface{}) { Respond(w, http.StatusOK, data) }

// Respond writes the success envelope with an explicit status code (health uses 503 while keeping the body).
func Respond(w http.ResponseWriter, status int, data interface{}) {
	baseHeaders(w)
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]interface{}{"ok": status < 400, "data": data})
}

// Error writes a SAFE error: a stable code and a fixed message, never internals.
func Error(w http.ResponseWriter, status int, code, message string) {
	baseHeaders(w)
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]interface{}{"ok": false, "error": code, "message": message})
}

var ErrBodyTooLarge = errors.New("body too large")

// DecodeJSON reads at most cfg.MaxBodyBytes and rejects unknown shapes / trailing data.
func DecodeJSON(w http.ResponseWriter, r *http.Request, cfg *config.Config, v interface{}) error {
	r.Body = http.MaxBytesReader(w, r.Body, cfg.MaxBodyBytes)
	dec := json.NewDecoder(r.Body)
	if err := dec.Decode(v); err != nil {
		var tooBig *http.MaxBytesError
		if errors.As(err, &tooBig) {
			return ErrBodyTooLarge
		}
		if errors.Is(err, io.EOF) {
			return nil // empty body = all defaults
		}
		return err
	}
	if dec.More() {
		return errors.New("trailing data")
	}
	return nil
}

// ---- rate limiter: per-key token bucket, in memory ----
// Vercel runs many short-lived instances, so this is a per-instance brake against bursts and loops;
// the authoritative abuse control is the short token lifetime. Documented in the README.
type Limiter struct {
	mu      sync.Mutex
	perMin  float64
	burst   float64
	buckets map[string]*bucket
	now     func() time.Time
}

type bucket struct {
	tokens float64
	last   time.Time
}

func NewLimiter(perMinute int) *Limiter {
	b := float64(perMinute) / 4
	if b < 10 {
		b = 10
	}
	return &Limiter{perMin: float64(perMinute), burst: b, buckets: map[string]*bucket{}, now: time.Now}
}

func (l *Limiter) Allow(key string) bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	now := l.now()
	b, ok := l.buckets[key]
	if !ok {
		if len(l.buckets) > 5000 { // keep memory bounded
			for k, v := range l.buckets {
				if now.Sub(v.last) > 2*time.Minute {
					delete(l.buckets, k)
				}
			}
		}
		b = &bucket{tokens: l.burst, last: now}
		l.buckets[key] = b
	}
	b.tokens += now.Sub(b.last).Seconds() * l.perMin / 60
	if b.tokens > l.burst {
		b.tokens = l.burst
	}
	b.last = now
	if b.tokens < 1 {
		return false
	}
	b.tokens--
	return true
}

// ClientIP is only used as a rate-limit key for requests that fail authentication.
func ClientIP(r *http.Request) string {
	if v := r.Header.Get("X-Forwarded-For"); v != "" {
		for i := 0; i < len(v); i++ {
			if v[i] == ',' {
				return v[:i]
			}
		}
		return v
	}
	return r.RemoteAddr
}

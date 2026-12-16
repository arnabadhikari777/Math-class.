// Package security holds the small, reusable security helpers of the HTTP layer: response headers, CORS, rate limiting
// and constant-time comparison. Authentication itself lives in package auth.
package security

import (
	"crypto/sha256"
	"crypto/subtle"
	"net/http"
	"sync"
	"time"
)

// SetBaseHeaders applies the headers every response gets.
func SetBaseHeaders(h http.Header, requestID, apiVersion string) {
	h.Set("X-Request-ID", requestID)
	h.Set("X-API-Version", apiVersion)
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("Cache-Control", "no-store")
	h.Set("X-Frame-Options", "DENY")
}

// CORS decides which browser origins may call the API (the HQM frontend and the Math Class site).
type CORS struct{ origins map[string]bool }

func NewCORS(origins []string) *CORS {
	c := &CORS{origins: map[string]bool{}}
	for _, o := range origins {
		c.origins[o] = true
	}
	return c
}

// Apply sets the CORS headers when the request's Origin is allowed. It returns whether the origin was allowed.
func (c *CORS) Apply(h http.Header, origin string) bool {
	if origin == "" || !(c.origins["*"] || c.origins[origin]) {
		return false
	}
	h.Set("Access-Control-Allow-Origin", origin)
	h.Set("Vary", "Origin")
	h.Set("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key, X-Request-ID")
	h.Set("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
	h.Set("Access-Control-Expose-Headers", "X-Request-ID, X-API-Version, Location")
	h.Set("Access-Control-Max-Age", "600")
	return true
}

// ConstantTimeEqual compares two secrets without leaking where they differ (hashing first hides the length too).
func ConstantTimeEqual(a, b string) bool {
	x, y := sha256.Sum256([]byte(a)), sha256.Sum256([]byte(b))
	return subtle.ConstantTimeCompare(x[:], y[:]) == 1
}

// Limiter is a sliding-window rate limiter keyed by caller.
type Limiter struct {
	mu     sync.Mutex
	max    int
	window time.Duration
	hits   map[string][]time.Time
}

func NewLimiter(max int, window time.Duration) *Limiter {
	return &Limiter{max: max, window: window, hits: map[string][]time.Time{}}
}

// Allow reports whether the key may proceed; retry is the wait before the next allowed request.
func (l *Limiter) Allow(key string) (bool, time.Duration) {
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

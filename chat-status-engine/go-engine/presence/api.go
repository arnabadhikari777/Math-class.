package presence

import (
	"context"
	"errors"
	"log"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/arnab-math-class/chat-status-engine/go-engine/auth"
	"github.com/arnab-math-class/chat-status-engine/go-engine/config"
	"github.com/arnab-math-class/chat-status-engine/go-engine/db"
	"github.com/arnab-math-class/chat-status-engine/go-engine/httpx"
)

var (
	limiter     *httpx.Limiter
	authLimiter = httpx.NewLimiter(30) // requests that FAIL authentication, per client IP
)

func rateFor(cfg *config.Config) *httpx.Limiter {
	if limiter == nil {
		limiter = httpx.NewLimiter(cfg.RateLimitPerMinute)
	}
	return limiter
}

// Serve is the whole /api/presence/* function. The thin Vercel entry file only calls this, so tests can use httptest.
func Serve(w http.ResponseWriter, r *http.Request) { serve(w, r, config.Get(), nil) }

// serve takes an optional ready database (tests); production passes nil and uses the cached client.
func serve(w http.ResponseWriter, r *http.Request, cfg *config.Config, svc *Service) {
	if !httpx.CORS(w, r, cfg) {
		return
	}
	if problems := cfg.Validate(); len(problems) > 0 {
		log.Printf("presence: invalid configuration: %s", strings.Join(problems, "; "))
		httpx.Error(w, http.StatusServiceUnavailable, "misconfigured", "The status engine is not configured.")
		return
	}
	if !cfg.Enabled {
		httpx.Error(w, http.StatusServiceUnavailable, "disabled", "The status engine is turned off.")
		return
	}
	action, rest := route(r.URL.Path)
	if action == "" {
		httpx.Error(w, http.StatusNotFound, "not_found", "Unknown endpoint.")
		return
	}
	wantMethod := http.MethodPost
	if action == "user" {
		wantMethod = http.MethodGet
	}
	if r.Method != wantMethod {
		w.Header().Set("Allow", wantMethod)
		httpx.Error(w, http.StatusMethodNotAllowed, "method_not_allowed", "Wrong HTTP method.")
		return
	}
	claims, err := auth.FromRequest(r, cfg, auth.TypeStatus)
	if err != nil {
		if !authLimiter.Allow(httpx.ClientIP(r)) {
			httpx.Error(w, http.StatusTooManyRequests, "rate_limited", "Too many requests.")
			return
		}
		switch {
		case errors.Is(err, auth.ErrExpiredToken):
			httpx.Error(w, http.StatusUnauthorized, "token_expired", "The token expired. Request a new one.")
		case errors.Is(err, auth.ErrMisconfig):
			httpx.Error(w, http.StatusServiceUnavailable, "misconfigured", "The status engine is not configured.")
		default:
			httpx.Error(w, http.StatusUnauthorized, "unauthorized", "Authentication failed.")
		}
		return
	}
	if !rateFor(cfg).Allow("sid:" + strconv.FormatInt(claims.StudentID, 10)) {
		w.Header().Set("Retry-After", "10")
		httpx.Error(w, http.StatusTooManyRequests, "rate_limited", "Too many requests.")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), cfg.MongoTimeout+3*time.Second)
	defer cancel()
	if svc == nil {
		d, err := db.Database(cfg)
		if err != nil {
			log.Printf("presence: mongo unavailable: %v", err)
			httpx.Error(w, http.StatusServiceUnavailable, "db_unavailable", "The status database is unavailable.")
			return
		}
		if err := db.EnsureIndexes(ctx, d); err != nil {
			log.Printf("presence: index setup failed: %v", err)
			httpx.Error(w, http.StatusServiceUnavailable, "db_unavailable", "The status database is unavailable.")
			return
		}
		svc = NewService(d, cfg)
	}
	switch action {
	case "heartbeat":
		handleHeartbeat(ctx, w, r, cfg, svc, claims)
	case "disconnect":
		handleDisconnect(ctx, w, r, cfg, svc, claims)
	case "batch":
		handleBatch(ctx, w, r, cfg, svc, claims)
	case "user":
		handleUser(ctx, w, svc, claims, rest)
	}
}

// route finds the action from the LAST path segments, so it works whatever prefix Vercel hands the function.
func route(p string) (action, rest string) {
	segs := strings.FieldsFunc(p, func(r rune) bool { return r == '/' })
	for i := len(segs) - 1; i >= 0; i-- {
		switch segs[i] {
		case "heartbeat", "disconnect", "batch":
			if i == len(segs)-1 {
				return segs[i], ""
			}
		case "user":
			if i >= len(segs)-2 {
				if i == len(segs)-2 {
					return "user", segs[i+1]
				}
				return "user", ""
			}
		}
	}
	return "", ""
}

func fail(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, httpx.ErrBodyTooLarge):
		httpx.Error(w, http.StatusRequestEntityTooLarge, "too_large", "The request is too large.")
	default:
		httpx.Error(w, http.StatusBadRequest, "bad_request", "The request is invalid.")
	}
}

func dbFail(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, ErrBadConnection):
		httpx.Error(w, http.StatusBadRequest, "bad_connection", "The connection id is invalid.")
	case errors.Is(err, ErrTooManyDevices):
		httpx.Error(w, http.StatusTooManyRequests, "too_many_connections", "Too many open connections for this account.")
	default:
		log.Printf("presence: database error: %v", err)
		httpx.Error(w, http.StatusServiceUnavailable, "db_unavailable", "The status database is unavailable.")
	}
}

func handleHeartbeat(ctx context.Context, w http.ResponseWriter, r *http.Request, cfg *config.Config, svc *Service, c *auth.Claims) {
	if auth.RequireWrite(c) != nil {
		httpx.Error(w, http.StatusForbidden, "readonly", "Read-only session: status is not updated.")
		return
	}
	var body struct {
		ConnectionID string `json:"connection_id"`
		DeviceLabel  string `json:"device_label"`
	}
	if err := httpx.DecodeJSON(w, r, cfg, &body); err != nil {
		fail(w, err)
		return
	}
	id, err := svc.Heartbeat(ctx, c.StudentID, body.ConnectionID, body.DeviceLabel, c.ShowSeen)
	if err != nil {
		dbFail(w, err)
		return
	}
	httpx.OK(w, map[string]interface{}{"connection_id": id, "ttl_seconds": int(cfg.ConnectionTTL.Seconds()),
		"heartbeat_seconds": cfg.HeartbeatSeconds})
}

func handleDisconnect(ctx context.Context, w http.ResponseWriter, r *http.Request, cfg *config.Config, svc *Service, c *auth.Claims) {
	if auth.RequireWrite(c) != nil {
		httpx.Error(w, http.StatusForbidden, "readonly", "Read-only session: status is not updated.")
		return
	}
	var body struct {
		ConnectionID string `json:"connection_id"`
	}
	if err := httpx.DecodeJSON(w, r, cfg, &body); err != nil {
		fail(w, err)
		return
	}
	if err := svc.Disconnect(ctx, c.StudentID, body.ConnectionID); err != nil {
		dbFail(w, err)
		return
	}
	httpx.OK(w, map[string]interface{}{"disconnected": true})
}

func handleBatch(ctx context.Context, w http.ResponseWriter, r *http.Request, cfg *config.Config, svc *Service, c *auth.Claims) {
	var body struct {
		StudentIDs []int64 `json:"student_ids"`
	}
	if err := httpx.DecodeJSON(w, r, cfg, &body); err != nil {
		fail(w, err)
		return
	}
	views, err := svc.Batch(ctx, c.StudentID, c.MayView, body.StudentIDs)
	if err != nil {
		dbFail(w, err)
		return
	}
	httpx.OK(w, map[string]interface{}{"presence": views})
}

func handleUser(ctx context.Context, w http.ResponseWriter, svc *Service, c *auth.Claims, rest string) {
	id, err := strconv.ParseInt(rest, 10, 64)
	if err != nil || id <= 0 {
		httpx.Error(w, http.StatusBadRequest, "bad_request", "The request is invalid.")
		return
	}
	views, err := svc.Batch(ctx, c.StudentID, c.MayView, []int64{id})
	if err != nil || len(views) != 1 {
		if err == nil {
			err = errors.New("empty result")
		}
		dbFail(w, err)
		return
	}
	httpx.OK(w, views[0])
}

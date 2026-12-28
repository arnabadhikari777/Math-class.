// Package signaling exposes the HTTP/WebSocket surface: /health /ready /ice /components /ws and admin panel.
package signaling

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"strconv"
	"strings"
	"sync/atomic"
	"time"

	"github.com/goppo/calling-server/internal/admin"
	"github.com/goppo/calling-server/internal/auth"
	"github.com/goppo/calling-server/internal/config"
	"github.com/goppo/calling-server/internal/native"
	"github.com/goppo/calling-server/internal/session"
	"github.com/goppo/calling-server/internal/turn"
	"github.com/gorilla/websocket"
)

const subprotocol = "goppo.v1"
const authPrefix = "auth."

type Server struct {
	cfg        *config.Config
	val        *auth.Validator
	mgr        *session.Manager
	turn       *turn.Manager
	admin      *admin.Server
	upgrader   websocket.Upgrader
	limit      *limiter
	loginLimit *limiter // admin password guesses, per client IP
	started    time.Time
	sockets    atomic.Int64
	draining   atomic.Bool
}

func New(cfg *config.Config, val *auth.Validator, mgr *session.Manager, tm *turn.Manager, adm *admin.Server) *Server {
	s := &Server{cfg: cfg, val: val, mgr: mgr, turn: tm, admin: adm, started: time.Now(), limit: newLimiter(cfg.RateLimitPerMinute), loginLimit: newLimiter(adminLoginsPerMinute)}
	s.upgrader = websocket.Upgrader{
		ReadBufferSize: 4096, WriteBufferSize: 4096,
		Subprotocols: []string{subprotocol},
		// A browser always sends Origin on WebSocket handshakes. A missing or unlisted Origin is refused.
		CheckOrigin: func(r *http.Request) bool { return cfg.OriginAllowed(r.Header.Get("Origin")) },
	}
	return s
}

func (s *Server) Drain() { s.draining.Store(true) }

func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/health", s.health)
	mux.HandleFunc("/ready", s.ready)
	mux.HandleFunc("/ice", s.ice)
	mux.HandleFunc("/components", s.components)
	mux.HandleFunc("/turn-status", s.turnStatus)
	mux.HandleFunc("/revoke", s.revoke)
	mux.HandleFunc("/ws", s.ws)
	if s.admin != nil {
		s.admin.Mount(mux)
	}
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			http.NotFound(w, r)
			return
		}
		writeJSON(w, 200, map[string]any{"service": "goppo-calling", "status": "ok"})
	})
	return s.secure(mux)
}

// secure applies strict CORS (exact origin allow-list), security headers and OPTIONS handling.
func (s *Server) secure(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := w.Header()
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("Cache-Control", "no-store")
		h.Set("Referrer-Policy", "no-referrer")
		h.Add("Vary", "Origin")
		// Admin panel is same-origin browser use from the Render URL; do not apply chat-site CORS to it.
		if strings.HasPrefix(r.URL.Path, "/admin") {
			if r.URL.Path == "/admin/login" && r.Method == http.MethodPost && !s.loginLimit.allow(clientIP(r, s.cfg.TrustProxy)) {
				w.Header().Set("Retry-After", "60")
				http.Error(w, "too many attempts", http.StatusTooManyRequests)
				return
			}
			if r.Method == http.MethodOptions {
				w.WriteHeader(http.StatusNoContent)
				return
			}
			next.ServeHTTP(w, r)
			return
		}
		origin := r.Header.Get("Origin")
		if origin != "" {
			if !s.cfg.OriginAllowed(origin) {
				if r.Method == http.MethodOptions {
					http.Error(w, "origin not allowed", http.StatusForbidden)
					return
				}
				// Same-origin-less callers (curl, Render's health checker) send no Origin and pass; a browser from an
				// unlisted origin still receives no CORS headers, so it cannot read the answer. /ws re-checks the origin.
			} else {
				h.Set("Access-Control-Allow-Origin", origin)
				h.Set("Access-Control-Allow-Methods", "GET, OPTIONS")
				h.Set("Access-Control-Allow-Headers", "Content-Type, X-Call-Token")
				h.Set("Access-Control-Max-Age", "600")
			}
		}
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

// /health: the process is up (used by Render's health check and for waking a sleeping free instance).
func (s *Server) health(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, 200, map[string]any{"status": "ok", "service": "goppo-calling"})
}

// /ready: 200 only when every native component loaded and passed its self-test and the server is not draining.
func (s *Server) ready(w http.ResponseWriter, r *http.Request) {
	ok := native.AllVerified() && !s.draining.Load()
	code := 200
	if !ok {
		code = 503
	}
	st := s.mgr.Stats()
	writeJSON(w, code, map[string]any{"ready": ok, "native_verified": native.AllVerified(), "draining": s.draining.Load(),
		"uptime_seconds": int(time.Since(s.started).Seconds()), "calls": st.Calls, "sockets": s.sockets.Load()})
}

func (s *Server) components(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, 200, map[string]any{"all_verified": native.AllVerified(), "components": native.Components(),
		"require_native": s.cfg.RequireNative, "architecture": "p2p-webrtc (media never reaches this server)"})
}

// /ice: STUN/TURN configuration. Requires a valid (unexpired, signed) call token; TURN credentials are short-lived.
// Format preserved for the existing frontend: { iceServers, ttl_seconds, turn_configured }.
func (s *Server) ice(w http.ResponseWriter, r *http.Request) {
	if !s.allow(w, r) {
		return
	}
	tok := r.Header.Get("X-Call-Token")
	claims, err := s.val.Verify(tok)
	if err != nil {
		writeJSON(w, 401, map[string]any{"error": "invalid_token"})
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
	defer cancel()
	servers, ttlSec, turnConfigured, err := s.turn.ICEServers(ctx, claims.UserID)
	if err == nil && !turnConfigured && s.cfg.TURNRequired {
		err = errors.New("TURN_REQUIRED is set but no TURN credentials are available")
	}
	if err != nil {
		log.Printf("ice provider error user=%d: %v", claims.UserID, err)
		writeJSON(w, 503, map[string]any{
			"error":           "turn_provider_unavailable",
			"message":         err.Error(),
			"turn_configured": false,
		})
		return
	}
	writeJSON(w, 200, map[string]any{
		"iceServers":      servers,
		"ttl_seconds":     ttlSec,
		"turn_configured": turnConfigured,
	})
}

// allow applies the per-IP rate limit and answers 429 when the budget is used up.
func (s *Server) allow(w http.ResponseWriter, r *http.Request) bool {
	if s.limit.allow(clientIP(r, s.cfg.TrustProxy)) {
		return true
	}
	w.Header().Set("Retry-After", "30")
	writeJSON(w, http.StatusTooManyRequests, map[string]any{"error": "rate_limited"})
	return false
}

// /turn-status: reports whether TURN credentials were loaded (never the credentials). It needs a valid camera token
// so strangers cannot enumerate the configuration; the admin panel and the -turncheck command show the same data.
func (s *Server) turnStatus(w http.ResponseWriter, r *http.Request) {
	if !s.allow(w, r) {
		return
	}
	if _, err := s.val.Verify(r.Header.Get("X-Call-Token")); err != nil {
		writeJSON(w, 401, map[string]any{"error": "invalid_token"})
		return
	}
	d := s.turn.Describe()
	d.LastProbe = nil // probe details are for the operator (admin panel / -turncheck)
	writeJSON(w, 200, d)
}

// /revoke: server-to-server call from Unpredictable Class. It ends a camera session at once so the browsers stop their
// streams immediately instead of waiting for their next status poll. Body: {"call_id","reason","ts"}; header
// X-Camera-Signature = hex(HMAC-SHA256(CAMERA_HMAC_SECRET, "revoke\n" + body)). Replay is harmless (idempotent) and a
// timestamp window keeps old captures useless.
func (s *Server) revoke(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		writeJSON(w, 405, map[string]any{"error": "method_not_allowed"})
		return
	}
	if !s.allow(w, r) {
		return
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, 2048))
	if err != nil {
		writeJSON(w, 400, map[string]any{"error": "bad_request"})
		return
	}
	mac := hmac.New(sha256.New, s.cfg.Secret)
	mac.Write([]byte("revoke\n"))
	mac.Write(raw)
	sig, derr := hex.DecodeString(r.Header.Get("X-Camera-Signature"))
	if derr != nil || !hmac.Equal(sig, mac.Sum(nil)) {
		writeJSON(w, 401, map[string]any{"error": "bad_signature"})
		return
	}
	var body struct {
		CallID string `json:"call_id"`
		Reason string `json:"reason"`
		TS     int64  `json:"ts"`
	}
	if json.Unmarshal(raw, &body) != nil || body.CallID == "" || len(body.CallID) > 64 {
		writeJSON(w, 400, map[string]any{"error": "bad_request"})
		return
	}
	if d := time.Now().Unix() - body.TS; d > 60 || d < -60 {
		writeJSON(w, 401, map[string]any{"error": "stale_request"})
		return
	}
	reason := "revoked"
	if body.Reason == "teacher_revoked" || body.Reason == "stopped" || body.Reason == "denied" {
		reason = body.Reason
	}
	found := s.mgr.Revoke(body.CallID, reason, time.Duration(s.cfg.MaxSessionSeconds)*time.Second)
	log.Printf("revoke call=%s reason=%s live=%s", body.CallID, reason, strconv.FormatBool(found))
	writeJSON(w, 200, map[string]any{"ok": true, "found": found})
}

func tokenFromProtocols(r *http.Request) string {
	for _, h := range r.Header.Values("Sec-WebSocket-Protocol") {
		for _, p := range strings.Split(h, ",") {
			if p = strings.TrimSpace(p); strings.HasPrefix(p, authPrefix) {
				return strings.TrimPrefix(p, authPrefix)
			}
		}
	}
	return ""
}

// /ws: the token travels in the Sec-WebSocket-Protocol header (not in the URL, so it never lands in access logs).
func (s *Server) ws(w http.ResponseWriter, r *http.Request) {
	if !s.allow(w, r) {
		return
	}
	if s.draining.Load() {
		http.Error(w, "server restarting", http.StatusServiceUnavailable)
		return
	}
	if !s.cfg.OriginAllowed(r.Header.Get("Origin")) {
		http.Error(w, "origin not allowed", http.StatusForbidden)
		return
	}
	claims, err := s.val.Consume(tokenFromProtocols(r))
	if err != nil {
		code := http.StatusUnauthorized
		msg := "invalid_token"
		if errors.Is(err, auth.ErrExpired) {
			msg = "token_expired"
		}
		if errors.Is(err, auth.ErrReplay) {
			msg = "token_replayed"
		}
		writeJSON(w, code, map[string]any{"error": msg})
		return
	}

	conn := session.NewConn(nil)
	// Attach BEFORE upgrading so refusals are plain HTTP statuses the client can act on.
	if _, err := s.mgr.Attach(claims, conn); err != nil {
		switch {
		case errors.Is(err, session.ErrBusy), errors.Is(err, session.ErrPeerBusy):
			writeJSON(w, 409, map[string]any{"error": "busy", "peer_busy": errors.Is(err, session.ErrPeerBusy)})
		case errors.Is(err, session.ErrEnded):
			writeJSON(w, 410, map[string]any{"error": "call_ended"})
		default:
			writeJSON(w, 403, map[string]any{"error": "forbidden"})
		}
		return
	}
	up, err := s.upgrader.Upgrade(w, r, http.Header{})
	if err != nil {
		s.mgr.Detach(claims, conn)
		return
	}
	s.sockets.Add(1)
	defer s.sockets.Add(-1)

	go s.writePump(up, conn)
	s.readPump(up, claims, conn)
}

const adminLoginsPerMinute = 5

const (
	readLimit  = 64 * 1024
	pongWait   = 45 * time.Second
	pingPeriod = 20 * time.Second
)

func (s *Server) readPump(c *websocket.Conn, claims *auth.Claims, conn *session.Conn) {
	defer func() {
		s.mgr.Detach(claims, conn)
		conn.Close(1000, "bye")
		_ = c.Close()
	}()
	c.SetReadLimit(readLimit)
	_ = c.SetReadDeadline(time.Now().Add(pongWait))
	c.SetPongHandler(func(string) error { return c.SetReadDeadline(time.Now().Add(pongWait)) })
	for {
		mt, data, err := c.ReadMessage()
		if err != nil {
			if websocket.IsUnexpectedCloseError(err, websocket.CloseGoingAway, websocket.CloseNormalClosure, websocket.CloseNoStatusReceived) {
				log.Printf("ws read user=%d call=%s: %v", claims.UserID, claims.CallID, err)
			}
			return
		}
		if mt != websocket.TextMessage {
			continue
		}
		_ = c.SetReadDeadline(time.Now().Add(pongWait)) // any traffic proves liveness
		s.mgr.Handle(claims, conn, data)
	}
}

func (s *Server) writePump(c *websocket.Conn, conn *session.Conn) {
	t := time.NewTicker(pingPeriod)
	defer t.Stop()
	write := func(msg []byte) bool {
		_ = c.SetWriteDeadline(time.Now().Add(10 * time.Second))
		return c.WriteMessage(websocket.TextMessage, msg) == nil
	}
	for {
		select {
		case msg := <-conn.Send:
			if !write(msg) {
				_ = c.Close()
				return
			}
		case req := <-conn.CloseReq:
			for { // flush what is already queued (e.g. the final session_end), then say goodbye
				select {
				case msg := <-conn.Send:
					write(msg)
					continue
				default:
				}
				break
			}
			_ = c.WriteControl(websocket.CloseMessage, websocket.FormatCloseMessage(req.Code, req.Reason), time.Now().Add(time.Second))
			_ = c.Close()
			return
		case <-t.C:
			_ = c.SetWriteDeadline(time.Now().Add(10 * time.Second))
			if err := c.WriteMessage(websocket.PingMessage, nil); err != nil {
				_ = c.Close()
				return
			}
		}
	}
}

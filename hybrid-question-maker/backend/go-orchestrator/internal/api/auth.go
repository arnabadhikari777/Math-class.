package api

import (
	"context"
	"net/http"
	"strconv"
	"strings"
	"time"

	"hybridquestionmaker/orchestrator/internal/auth"
)

// ---- sign-in -----------------------------------------------------------------------------------------------

func (s *Server) ssoExchange(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	if s.Cfg.SSOSecret == "" || s.Cfg.SessionSecret == "" {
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
	c, err := auth.Verify([]byte(s.Cfg.SSOSecret), body.Token, now, auth.Want{Issuer: s.Cfg.SSOIssuer, Audience: s.Cfg.SSOAudience, Typ: auth.TypLaunch, MaxLife: auth.MaxLaunchWindow})
	if err != nil {
		fail(w, r, 401, "invalid_token", "The sign-in link is invalid or has expired. Open Hybrid Question Maker again from Math Class.", nil)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
	defer cancel()
	first, nerr := s.Nonces.Use(ctx, c.Jti, time.Unix(c.Exp, 0))
	if nerr != nil {
		s.Log.Error("nonce store failed", "error", nerr.Error())
		fail(w, r, 503, "sso_unavailable", "Sign-in is temporarily unavailable; try again", nil)
		return
	}
	if !first { // replay
		s.Log.Warn("sso token replay refused", "sub", c.Sub)
		fail(w, r, 401, "invalid_token", "The sign-in link is invalid or has expired. Open Hybrid Question Maker again from Math Class.", nil)
		return
	}
	tok, exp := s.newSession(c.Sub, c.Name, now, now)
	ok(w, 200, map[string]any{"session_token": tok, "expires_at": exp.UTC().Format(time.RFC3339), "teacher": map[string]any{"id": c.Sub, "name": c.Name}})
}

func (s *Server) newSession(sub, name string, authTime, now time.Time) (string, time.Time) {
	exp := now.Add(s.Cfg.SessionTTL)
	if limit := authTime.Add(s.Cfg.SessionMaxAge); exp.After(limit) {
		exp = limit
	}
	return auth.Sign([]byte(s.Cfg.SessionSecret), auth.Claims{Iss: sessionIssuer, Aud: sessionAudience, Sub: sub, Name: name, Typ: auth.TypSession,
		Iat: now.Unix(), Exp: exp.Unix(), AuthTime: authTime.Unix()}), exp
}

func (s *Server) sessionRefresh(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	tok := strings.TrimSpace(strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer "))
	c, err := auth.Verify([]byte(s.Cfg.SessionSecret), tok, time.Now(), auth.Want{Issuer: sessionIssuer, Audience: sessionAudience, Typ: auth.TypSession})
	if err != nil || c.AuthTime == 0 {
		fail(w, r, 400, "not_a_session", "Only a signed-in session can be refreshed", nil)
		return
	}
	now := time.Now()
	at := time.Unix(c.AuthTime, 0)
	if now.Sub(at) >= s.Cfg.SessionMaxAge {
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

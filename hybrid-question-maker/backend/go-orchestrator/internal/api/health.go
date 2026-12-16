package api

import (
	"context"
	"net/http"
	"strings"
	"time"

	"hybridquestionmaker/orchestrator/internal/security"
)

func (s *Server) liveness(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	ok(w, 200, map[string]any{"status": "ok", "service": Service, "api_version": APIVersion, "version": Version, "phase": Phase,
		"time": time.Now().UTC().Format("2006-01-02T15:04:05+00:00"), "implementation": "go"})
}

// readiness reports REAL dependencies: a live MongoDB ping and a live system.health call to every required engine.
func (s *Server) readiness(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
	defer cancel()
	dbCheck := map[string]any{"status": "ok", "mode": "memory"}
	dbOK := true
	if s.DB != nil {
		t0 := time.Now()
		dbCheck["mode"], dbCheck["name"] = "mongodb", s.DB.Name()
		dbCheck["latency_ms"] = float64(time.Since(t0).Microseconds()) / 1000
		if err := s.DB.Ping(ctx); err != nil {
			dbOK = false
			dbCheck["status"], dbCheck["code"] = "down", "unreachable"
		} else {
			dbCheck["latency_ms"] = float64(time.Since(t0).Microseconds()) / 1000
		}
	}
	missing := s.Manager.Missing(s.Cfg.RequiredEngines)
	for _, n := range s.Cfg.RequiredEngines {
		if !contains(missing, n) {
			_, _ = s.Manager.CheckHealth(ctx, n)
		}
	}
	notReady := s.Manager.RequiredReady(s.Cfg.RequiredEngines)
	if notReady == nil {
		notReady = []string{}
	}
	if missing == nil {
		missing = []string{}
	}
	engOK := len(notReady) == 0
	if len(missing) > 0 { // an engine whose manifest is missing from the image must not look "ready"
		engOK = false
	}
	checks := map[string]any{
		"database":      dbCheck,
		"database_init": map[string]any{"status": s.DBInit},
		"engines":       map[string]any{"status": map[bool]string{true: "ok", false: "down"}[engOK], "required": s.Cfg.RequiredEngines, "not_ready": notReady, "not_installed": missing},
		"contracts":     map[string]any{"status": "ok", "schemas": len(s.Contracts.Names())},
	}
	if dbOK && engOK && !strings.HasPrefix(s.DBInit, "failed") {
		ok(w, 200, map[string]any{"status": "ready", "checks": checks})
		return
	}
	fail(w, r, 503, "dependency_unavailable", "A required dependency is not available", map[string]any{"status": "degraded", "checks": checks})
}

func (s *Server) internalPing(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	sup := r.Header.Get("X-Internal-Secret")
	if sup == "" || s.Cfg.InternalSecret == "" || !security.ConstantTimeEqual(sup, s.Cfg.InternalSecret) {
		fail(w, r, 401, "unauthorized", "Missing or invalid internal credentials", nil)
		return
	}
	ok(w, 200, map[string]any{"pong": true})
}

func contains(l []string, s string) bool {
	for _, x := range l {
		if x == s {
			return true
		}
	}
	return false
}

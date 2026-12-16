package api

import (
	"context"
	"net/http"
	"strings"
	"time"

	"hybridquestionmaker/orchestrator/internal/config"
	"hybridquestionmaker/orchestrator/internal/contracts"
	"hybridquestionmaker/orchestrator/internal/generation"
	"hybridquestionmaker/orchestrator/internal/scheduler"
)

// systemStatus is the one call the dashboard needs: what is configured, what is connected, what is running. It contains
// no secret - only booleans, counts and names.
func (s *Server) systemStatus(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	db := map[string]any{"mode": "memory"}
	if s.DB != nil {
		db = map[string]any{"mode": "mongodb", "name": s.DB.Name(), "init": s.DBInit}
		if inv, err := s.DB.Inventory(ctx); err != nil {
			db["error"] = "database inventory is not available"
		} else {
			db["inventory"] = inv
		}
	}
	g := s.Cfg.Gemini
	rt := s.aiRuntime() // the engine's own provider report (cached from its last health check: never a live AI call)
	gemReq := 0
	if gd, isMap := rt["gemini"].(map[string]any); isMap {
		if n, isNum := gd["api_requests_made"].(float64); isNum {
			gemReq = int(n)
		}
	}
	ok(w, 200, map[string]any{
		"service": Service, "version": Version, "api_version": APIVersion, "phase": Phase, "environment": s.Cfg.Env,
		"uptime_s": int(time.Since(s.started).Seconds()),
		"database": db,
		"gemini": map[string]any{"configured": g.KeyCount > 0, "key_count": g.KeyCount, "default_model": g.DefaultModel, "thinking_level": g.ThinkingLevel,
			"structured_output": g.Structured, "max_output_tokens": g.MaxOutputTokens, "requests_made": gemReq, "note": "Kept for older dashboards: see \"ai\" for every provider. API keys stay inside the engine and are never shown."},
		"ai":               s.aiStatus(rt),
		"sso":              map[string]any{"configured": s.Cfg.SSOSecret != "", "issuer": s.Cfg.SSOIssuer, "audience": s.Cfg.SSOAudience},
		"engines":          s.Manager.Status(),
		"required_engines": s.Cfg.RequiredEngines,
		"engine_problems":  s.Manager.Problems(),
		"resources":        s.Manager.Resources(),
		"contracts":        map[string]any{"protocol_version": contracts.ProtocolVersion, "schemas": s.Contracts.Names(), "phase1_operations": contracts.Phase1Operations, "workflow_operations": contracts.WorkflowOperations},
		"warnings":         s.Cfg.Warnings,
	})
}

// aiRuntime returns the "details" of the AI engine's last health check ({} until the first check has run).
func (s *Server) aiRuntime() map[string]any {
	for _, e := range s.Manager.Status() {
		if e.Name == generation.GeminiEngine && e.Health != nil && e.Health.Details != nil {
			return e.Health.Details
		}
	}
	return map[string]any{}
}

// aiStatus is the provider-independent picture: what is configured (from the server settings, counts only) next to what the engine
// observed while running (usable keys, rate limits, authentication failures, last success). It never contains a key, a header or
// a provider's answer, and it is built without calling any AI service.
func (s *Server) aiStatus(rt map[string]any) map[string]any {
	a := s.Cfg.AI
	provs := make([]map[string]any, 0, len(config.KnownProviders))
	for _, n := range config.KnownProviders {
		p := a.Providers[n]
		provs = append(provs, map[string]any{"provider": n, "configured": p.KeyCount > 0, "key_count": p.KeyCount, "model": p.Model, "structured": p.Structured,
			"is_default": n == a.DefaultProvider})
	}
	out := map[string]any{"default_provider": a.DefaultProvider, "fallback_enabled": a.FallbackEnabled, "order": a.Order(), "configured_order": a.Configured(),
		"timeout_s": a.TimeoutSeconds, "max_retries": a.MaxRetries, "providers": provs, "runtime_available": false}
	if live, isMap := rt["ai"].(map[string]any); isMap {
		out["runtime"], out["runtime_available"] = live, true // per provider: state, ready, usable_key, rate_limited_for_s, last_success_at, last_error_category ...
	}
	return out
}

func (s *Server) listEngines(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	ok(w, 200, map[string]any{"engines": s.Manager.Status(), "problems": s.Manager.Problems()})
}

func (s *Server) checkEngine(w http.ResponseWriter, r *http.Request, v map[string]string) {
	ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
	defer cancel()
	rep, err := s.Manager.CheckHealth(ctx, v["name"])
	if err != nil {
		fail(w, r, 404, "engine_not_found", "Unknown engine", nil)
		return
	}
	ok(w, 200, rep)
}

// ---- tasks (public endpoint: only system.* operations are schedulable; business operations run inside orchestrator workflows) -------------------------------------------------

func (s *Server) submitTask(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	p := principalOf(r)
	if okRate, retry := s.limiter.Allow("tasks:" + p.Name); !okRate {
		w.Header().Set("Retry-After", itoa(int(retry.Seconds())+1))
		fail(w, r, 429, "too_many_requests", "Too many requests; wait a moment", nil)
		return
	}
	var body struct {
		Engine    string         `json:"engine"`
		Operation string         `json:"operation"`
		Params    map[string]any `json:"params"`
		TimeoutMS int            `json:"timeout_ms"`
	}
	if !readJSON(w, r, &body) {
		return
	}
	spec := scheduler.Spec{Engine: strings.TrimSpace(body.Engine), Operation: strings.TrimSpace(body.Operation), Params: body.Params}
	if body.TimeoutMS > 0 {
		spec.Timeout = time.Duration(min(body.TimeoutMS, 60000)) * time.Millisecond
	}
	t := s.Scheduler.Submit(r.Context(), p.Name, spec)
	if t.Status == scheduler.Succeeded {
		ok(w, 200, t)
		return
	}
	status := 502
	switch {
	case t.Error == nil:
	case t.Error.Code == contracts.ErrPhaseBoundary || t.Error.Code == contracts.ErrUnsupportedOp:
		status = 422
	case t.Status == scheduler.Rejected && t.Error.Code == contracts.ErrInvalidRequest:
		status = 400
	case t.Status == scheduler.Rejected:
		status = 422
	case t.Error.Retryable:
		status = 503
	}
	msg := "The task failed"
	code := "task_failed"
	if t.Error != nil {
		msg, code = t.Error.Message, t.Error.Code
	}
	fail(w, r, status, code, msg, map[string]any{"task": t})
}

func (s *Server) listTasks(w http.ResponseWriter, r *http.Request, _ map[string]string) {
	ok(w, 200, map[string]any{"tasks": s.Scheduler.List(principalOf(r).Name)})
}

func (s *Server) getTask(w http.ResponseWriter, r *http.Request, v map[string]string) {
	t, found := s.Scheduler.Get(principalOf(r).Name, v["id"])
	if !found {
		fail(w, r, 404, "not_found", "Task not found", nil)
		return
	}
	ok(w, 200, t)
}

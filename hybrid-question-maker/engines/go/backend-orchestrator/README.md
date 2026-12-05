# Backend orchestrator (Go)

`orchestrator serve` is the production backend: HTTP API (`docs/API.md`), authentication/authorization, CORS, request ids and structured JSON logs, MongoDB persistence
(official Go driver, collection `hqm_jobs` in the dedicated `hybrid_*` database), background jobs with worker slots, pipelines A-D, progress, cancellation, retries/timeouts,
per-engine concurrency limits and a safe work directory. CLI helpers from Phase 1.1 remain: `orchestrator [-engines DIR] version|engines|ping <engine>|check`.

```
cmd/orchestrator     main, serve
internal/config      environment configuration and validation (no secret values in errors)
internal/api         router, middleware, auth, rate limit, handlers
internal/service     job runner, pipelines A-D, structured content, AI validation
internal/orchestrator engine calls: lookup, concurrency, timeout, retry
internal/runner      one engine process per call over JSON Lines (HYBRID_WORK_DIR, env allow-lists)
internal/jobs        job record + state machine, Memory and Mongo stores
internal/workspace   uploads (content-type detection, limits), safe paths, cleanup
internal/registry    engine discovery from engine.json manifests
tests/               Go tests (see docs/TESTING.md)
```
Build: `go mod tidy && go build ./cmd/orchestrator` (see docs/INSTALL.md; `go.sandbox.mod` is only for networks that cannot reach go.mongodb.org / golang.org).
Engines never call each other; this service decides the order and passes files by reference.

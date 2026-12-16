# PHASE 1 - Architecture of Hybrid Question Maker 2.0

Hybrid Question Maker (HQM) 2.0 is a new architecture. The previous HQM (PDF/image upload, OCR, extraction and an
AI pipeline driven by a Python/Go mix) was cancelled. **Phase 1 builds only the foundation**: the Go controller, the engine
lifecycle and health interfaces, the JSON contracts, the database access layer, the deployment and a small frontend. No
question generation, no verification algorithm, no sorting/classification/review/import exists yet.

## 1. The picture

```
 Math Class (PythonAnywhere, unchanged)                Render project "Hybrid Question Maker"
 ┌──────────────────────────────┐   launch link         ┌─────────────────────────────────────┐
 │ Teacher dashboard            │  #launch=<60 s token> │ hybrid-question-maker-web (static)  │
 │  /teacher/hybrid/launch ─────┼──────────────────────▶│ frontend/  HTML + CSS + JavaScript  │
 │  /teacher/hybrid/bank (page) │◀── back=<math class>  └──────────────┬──────────────────────┘
 └───────────────┬──────────────┘                                      │ HTTPS, JSON, Bearer session
                 │ Question Bank page calls the API directly           ▼
                 └────────────────────────────────────▶ ┌─────────────────────────────────────┐
                                                        │ hybrid-question-maker-api (Docker)  │
                                                        │ GO ORCHESTRATOR  (the only controller)
                                                        │  api · auth · config · security ·   │
                                                        │  logging · database · contracts ·   │
                                                        │  engine_manager · scheduler         │
                                                        └───┬─────────┬─────────┬────────┬────┘
                                          stdin/stdout JSON │         │         │        │      MongoDB Atlas
                                          Lines, protocol 2 ▼         ▼         ▼        ▼      (existing DB)
                                                      Python    Rust      C++      Java      ◀──── Go only
                                                      gemini-   answer-   answer-  question-
                                                      engine    verif.    verif.   export
 Assembly module: separate, not linked into anything in Phase 1.
```

Engines are **child processes of Go**. They have no network port, no database access, no access to each other and no way
to start anything. Everything an engine ever does is the answer to one request line that Go sent on its stdin.

## 2. Who does what (programming languages)

| Language | Role | Status in Phase 1 |
|---|---|---|
| **Go** | **Main system controller.** Backend, orchestration, engine lifecycle, registration, health monitoring, scheduling, assignment, execution coordination, inter-engine communication (engines never talk to each other - Go is the only hop), retry/failure management, all database operations, API, authentication integration, logging, configuration, resource monitoring. | Implemented (`backend/go-orchestrator`). |
| **Python** | AI engine: Gemini API communication, AI instruction execution, AI-generated question processing, response parsing, structured JSON handling. Never a backend, never a controller. | `engines/python/gemini-engine`: protocol, health, and loading/validation of the Gemini settings. **Contains no HTTP client; sends no request.** |
| **Rust** | Answer verification: verification logic, data validation, reliable result handling. | `engines/rust/answer-verification`: protocol, lifecycle, health. No algorithm. |
| **C++** | Answer verification: independent algorithms, mathematical/computational validation, performance-sensitive checks. | `engines/cpp/answer-verification`: protocol, lifecycle, health. No algorithm. |
| **Java** | Dedicated utility engine for question-data formatting and export. Never a controller. | `engines/java/question-export`: protocol, lifecycle, health. No export logic. |
| **JavaScript** | Frontend interaction, dashboard, API communication, UI state. No TypeScript. | `frontend/js` (ES modules, no framework, no dependencies). |
| **HTML / CSS** | Structure / layout, styling, responsive and dark-mode design. | `frontend/index.html`, `frontend/css`. |
| **Assembly** | Future low-level optimisation. Never controls workflow. | `engines/assembly/optimized-routines`: a one-instruction ABI probe that proves the NASM/ABI pipeline, nothing else. Not linked or built by deployment. |
| **JSON** | The only data-exchange format between Go and every engine, with schema validation and one error shape. | `shared/contracts` (schemas + examples). |

There is **no C engine**: C is excluded from the architecture (a test fails if a `.c`/`.h` file appears).

## 3. Go's orchestration architecture

`backend/go-orchestrator` (module `hybridquestionmaker/orchestrator`, binary `hqm-orchestrator`):

| Package | Responsibility |
|---|---|
| `cmd/hqm-orchestrator` | `serve` (production), `check-config` (validate the environment, no network), `engines` (list manifests, start nothing), `version`. |
| `internal/config` | Reads and **validates every environment variable at start-up**; reports all problems at once and never prints a secret. |
| `internal/logging` | JSON logs on stdout; values of secret-like fields, MongoDB URIs, bearer tokens, JWTs and Google keys are redacted. |
| `internal/security` | Response headers, CORS allow-list, constant-time comparison, rate limiter. |
| `internal/auth` | Math Class launch-token verification (HS256, issuer/audience/type/lifetime checks) and session tokens. **Unchanged from the previous deployment** (same file, same tests). |
| `internal/database` | MongoDB connection (existing variables), non-destructive initialisation, read-only inventory, the single-use SSO nonce store. |
| `internal/contracts` | Loads `shared/contracts/schemas`, validates every message that crosses a process boundary, defines error codes and Phase 1 operations. |
| `internal/engine_manager` | **Engine Manager**: registration, discovery, start/stop, startup handshake, health checks, timeouts, crash detection, automatic restart with a limit, resource monitoring. |
| `internal/scheduler` | **Scheduler**: applies the Phase 1 policy, assigns the engine, runs the task with bounded retries, keeps a per-owner task history. |
| `internal/api` | HTTP layer (`/api/v1`). Talks to the Scheduler and the Engine Manager, never to an engine directly. |
| `internal/questionbank` | The Question Bank data model/store used by the Math Class bank page, and the Go validator for teacher edits (see section 8). |

### Engine Manager (what exists in Phase 1)

| Required capability | Implementation |
|---|---|
| Engine registration | `Register` / `Discover(dir)` reads every `engines/*/*/engine.json`, validates it against `engine-manifest.schema.json`. A manifest that declares any operation outside Phase 1, lacks the lifecycle operations, uses protocol 1, or duplicates a name is **refused** (`phase_boundary`). |
| Availability / health checks | `CheckHealth` sends `system.health`, validates the reply against `health.schema.json`; `RequiredReady` feeds `/api/v1/health/ready`. A background monitor repeats it every `HYBRID_ENGINE_HEALTH_INTERVAL_S` (30 s). |
| Startup / shutdown | `Start` launches the process and performs a handshake (Go sends `system.ping`); `Stop` sends `system.shutdown`, closes stdin, kills the process group after 3 s. `SIGTERM` to Go stops every engine (verified: no orphans). |
| Task assignment / execution | Done by the Scheduler → `Manager.Execute(Instruction)`. Go decides the engine; the engine must declare the operation. |
| Timeout handling | Per-request deadline; on expiry the process is killed (its protocol state is unknown) and the error `engine_timeout` (retryable) is returned. |
| Error handling | Every failure is mapped to one error code: `invalid_json`, `invalid_request`, `unsupported_protocol`, `unsupported_operation`, `phase_boundary`, `internal_error`, `engine_unavailable`, `engine_timeout`, `engine_crashed`, `invalid_engine_response`, `task_rejected`, `cancelled`. |
| Retry management | Scheduler retries only `retryable` errors (timeout, crash, unavailable), at most `HYBRID_ENGINE_RETRIES` (3) attempts with backoff; the Manager restarts a dead engine at most 5 times per 5 minutes (crash-loop protection). |
| Execution status reporting | `GET /api/v1/tasks[/{id}]` (per owner, in memory, last 100) and `GET /api/v1/engines`. |
| Structured logging | One JSON line per engine call and per task with engine, task id, operation, duration, error code. |
| Resource monitoring | Go goroutines/heap and the resident memory (VmRSS) of every engine process, in `GET /api/v1/system/status`. |

### Why no engine can orchestrate another

1. **No channel exists.** An engine's only connection is its own stdin/stdout to Go. There is no socket, no shared file protocol.
2. **No instruction path.** The protocol has only requests from Go and responses to Go. An engine cannot create a request.
3. **Silence rule.** An engine that writes anything before being instructed is killed and reported (`invalid_engine_response`), and a
   response whose `request_id` or engine name does not match the request is rejected.
4. **Environment allow-list.** An engine only receives the variables named in its own manifest; only the Gemini engine receives
   the Gemini settings. No engine receives `HYBRID_*` secrets.
5. **Static guarantees** (tests): engine sources contain no process-spawning or socket code and never mention another engine; only the
   Scheduler calls `Execute`; the Go code outside the HTTP layer imports no HTTP client.

### Phase policy

The Scheduler accepts exactly `system.ping`, `system.health`, `system.describe` (and `system.shutdown` is Manager-only).
Anything else - for example `gemini.generate_questions`, `verify.answer`, `export.questions` - is rejected with
`phase_boundary` **before any engine is contacted**. Engines additionally answer `unsupported_operation` to anything but these
four operations. Later phases extend this policy and the manifests deliberately, in one place each.

## 4. Engine protocol (v2)

JSON Lines over stdin/stdout, one request line → exactly one response line, sequentially. Full contract, examples and rules:
`shared/contracts/README.md` and `shared/contracts/schemas/*.schema.json`. Go validates every request before sending and every
response after receiving (fail closed). Four independent implementations (Python, Rust, C++, Java) are checked by the same
conformance battery (`tests/conformance`) with a different schema validator than Go's.

## 5. HTTP API (`/api/v1`)

All responses use one envelope: `{"ok":true,"data":…}` or `{"ok":false,"error":{"code","message","request_id"}}`.

| Method & path | Auth | Purpose |
|---|---|---|
| `GET /health` | no | Liveness (used by Render). |
| `GET /health/ready` | no | Real readiness: live MongoDB ping + live `system.health` of every required engine. `503` when something is down. |
| `GET /internal/ping` | `X-Internal-Secret` | Existing internal ping. |
| `POST /auth/sso/exchange` | no (token in body) | Math Class launch token → session token (single use). |
| `POST /auth/session/refresh`, `GET /auth/me` | session | Session handling. |
| `GET /system/status` | session | Version, database inventory, Gemini settings summary (no secrets, `requests_made: 0`), engines, resources, contracts. |
| `GET /engines`, `POST /engines/{name}/health` | session | Engine status; force a health check. |
| `POST /tasks`, `GET /tasks`, `GET /tasks/{id}` | session | Submit/inspect a Phase 1 task (diagnostics). Business operations → `422 phase_boundary`. |
| `GET/POST /questions`, `GET/PATCH/DELETE /questions/{id}`, `POST /questions/export`, `POST /questions/bulk-delete`, `PUT/DELETE /questions/{id}/image`, `GET/PATCH/DELETE /question-sets[/{id}]` | session | **Preserved** Question Bank API used by the existing Math Class bank page (section 8). |

There are no `/jobs`, upload, OCR or extraction endpoints any more (they answer `404`; a test checks this).

## 6. Frontend

Plain ES modules, no framework, no TypeScript, no runtime dependency. `js/config.js` (single place for the API address,
`config.json` written at build time), `js/api.js` (only code that talks to Go; maps network failure/timeout/401 to typed errors),
`js/auth.js` (launch-link handling), `js/app.js` (state machine: loading → sign-in needed / server unreachable / dashboard / session ended),
`js/ui.js` (DOM helpers; text is always set with `textContent`, never `innerHTML`). The page has a connection-status indicator,
stale-data banner, retry, sign-out and a read-only system overview. It has **no upload control and no generation screen**.

## 7. Security summary

Launch token: HMAC-SHA256, `iss=math-class`, `aud=hybrid-question-maker`, 60 s lifetime, single use (nonce stored in MongoDB with TTL);
session tokens use a separate secret and cannot be used as launch tokens. Fragment is removed from the address bar before anything else.
No admin role: the Math Class teacher is the only operator and sees only their own data. Secrets are never logged or returned;
CSP limits the frontend to itself and the API origin; engines get a minimal environment.

## 8. Decisions and deviations to review

1. **The Question Bank API is preserved.** The Math Class "Hybrid Question Bank" page (not modified) calls `/questions…` and
   `/question-sets…` on this service. Removing them would have broken Math Class, which the brief forbids, so they stay. They
   previously validated edits through the old Python `mcq-engine`; that engine is removed, so the validation rules were **ported
   to Go** and are checked against 51 vectors produced by the original Python code (identical results, identical duplicate-protection hashes).
   This is the only business logic that remains outside "foundation"; it is Math Class compatibility, not a new workflow.
2. **`hqm_jobs` is left alone.** The code that used it is gone; the collection and its records are untouched and not created on a fresh database.
3. **Assembly contains one ABI probe routine** rather than nothing, so that the toolchain is proven; it is documented as a probe.
4. **JSON Schema validator in Go is a subset** (type, enum, const, required, properties, additionalProperties, items, length/size/range, pattern,
   `$ref`, allOf/anyOf/oneOf/not, if/then/else). A schema that uses any other keyword is refused when loaded, so nothing is silently unenforced.
5. **Engines are long-lived processes** (protocol v2) rather than one process per request (protocol v1): lifecycle, health and "silent until instructed" need a resident process.
6. **Java engine uses plain `javac`** (no Maven/Gradle) because Phase 1 needs no libraries; revisit when export libraries are needed.
7. **Render free plan memory:** measured idle resident memory of the orchestrator and its four engines is about 69 MB (Go 15.5, Java 36.3, Python 11.6, C++ 3.4, Rust 2.1), far inside the 512 MB limit. It was measured on a local Linux machine, not on Render.

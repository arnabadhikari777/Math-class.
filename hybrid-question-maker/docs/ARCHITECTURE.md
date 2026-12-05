# Architecture

## Language allocation (approved)
| Task | Language | Why (short) |
|---|---|---|
| Orchestration, concurrency, engine management, retries, job status | Go | cheap goroutines, single static binary, strong process/timeout control |
| PDF extraction | Python | best PDF libraries (PyMuPDF/pypdf) |
| AI integration, orchestration of model calls, verification | Python | provider SDKs/HTTP clients, symbolic math (sympy) |
| OCR | C++ | native OCR libraries (e.g. Tesseract) and speed |
| Image processing | C++ | native image libraries (e.g. OpenCV) and speed |
| Frontend | TypeScript / JavaScript | browser |

## Target topology (one orchestration architecture)
```
Browser (TypeScript, static site)
      |  HTTPS, JSON, /api/v1/*
      v
Go backend orchestrator  --- MongoDB (database hybrid_*, collections hqm_*)
      |  one process per request: JSON line on stdin -> JSON line on stdout
      +--> engines/python/pdf-extraction
      +--> engines/python/ai-engine         (provider keys only in this process's environment)
      +--> engines/cpp/ocr-engine
      +--> engines/cpp/image-processing
```
- **Go is the only component that decides what runs, when, how often, and records job status.**
  Engines never call each other and never call the orchestrator; pipelines (PDF -> OCR -> AI) are composed by Go.
- Engines communicate only through the contracts in `shared/contracts` (see `docs/ENGINES.md`).
- No microservices, Redis or Kafka: engines are child processes of the orchestrator, jobs live in MongoDB.
- Engines and orchestrator are deployed together (they share a host and a work directory); the frontend is deployed separately.

## Flask backend: compatibility and migration strategy
The Phase 1 Flask API (`backend/`, package `hqm`) works and stays untouched in Phase 1.1. It only offers
`/api/v1/health`, `/api/v1/health/ready` and `/api/v1/internal/ping`; it contains no business logic.

| Step | State |
|---|---|
| **Now (1.1)** | Flask is the only HTTP API. Go has a CLI and the engine runtime, no HTTP. |
| **Freeze** | No new endpoints are added to Flask. New API surface is built in Go. |
| **Phase 2a** | Go gains an HTTP server with the job API (`docs/API.md`), the same envelope, request-id, CORS, config rules and error codes as Flask. |
| **Parity** | Go reproduces the three existing endpoints; Flask's test suite (`backend/tests`) is the executable specification Go must satisfy (port them as Go/HTTP tests). |
| **Cut-over** | Frontend uses the Go URL only. Flask is removed from `deployment/` and from the repo in a separate, announced change. |
| **Interim proxy (only if needed)** | If Flask has been deployed for real use before cut-over, Go proxies unknown `/api/v1/*` paths to it (strangler). Otherwise skip this step. |

**Decision D1 (please confirm):** because Flask has no business logic yet and was never required to be
deployed, the recommendation is to **deploy only Go in production** and keep Flask as a reference and
test oracle until parity is reached. If you prefer to keep Flask as a permanent public gateway with Go
internal, say so before Phase 2; it changes only the topology above, not the engines or contracts.

MongoDB: the collections (`hqm_*`) and the isolation rule (database name must start with `hybrid`) are
language-neutral. When Go takes over it uses the official MongoDB Go driver (a Phase 2 dependency, not added now)
and `backend/hqm/database/init.py` is ported; until then it remains the single definition of collections.

## Folder responsibilities
| Folder | Owns |
|---|---|
| `backend/` | Phase 1 Flask API, its config validation, health, MongoDB isolation guard |
| `engines/go/backend-orchestrator` | discovery, execution, retries, concurrency, job state (`internal/*`), CLI |
| `engines/python/*`, `engines/cpp/*` | one engine each: `engine.json`, source, tests, build file, README |
| `shared/contracts` | the only cross-language agreements (JSON Schema) |
| `shared/conformance` | proves every engine and schema obey the contracts |
| `frontend/` | UI project config and typed contracts |
| `docs/`, `deployment/` | documentation, hosting templates |

## Phase 2 boundaries
Phase 1.1 delivers: contracts, manifests, discovery, runner, retry/status/concurrency logic, skeleton engines,
build files, tests. Phase 2 may add, per engine, only the operations already listed under `planned_operations`
in its `engine.json`, and in the orchestrator: HTTP API, MongoDB job persistence, work-directory handling,
pipelines, auth. Not part of 1.1 and not started: PDF extraction, OCR, image processing, any AI call, question generation,
uploads, Docker image, production deployment.

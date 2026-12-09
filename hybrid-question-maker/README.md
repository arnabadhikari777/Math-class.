# Hybrid Question Maker

A separate system inside the Arnab Math Class repository: own code, config, dependencies, MongoDB
database, logs and deployment. Math Class does not import this folder; the two meet only through (1) a signed single-use sign-in
token, (2) HTTPS calls made by the teacher's browser, and (3) the "Hybrid Question Bank" import into Math Class's existing tables.

## Approved language allocation
| Component | Language | Folder |
|---|---|---|
| Backend orchestrator (coordination, concurrency, engine management) | **Go** | `engines/go/backend-orchestrator` |
| PDF extraction engine | **Python** | `engines/python/pdf-extraction` |
| AI engine (LLM integration, generation, reasoning, verification) | **Python** | `engines/python/ai-engine` |
| MCQ processing engine (validate / normalise AI output; no AI, no database) | **Python** | `engines/python/mcq-engine` |
| OCR engine | **C++** | `engines/cpp/ocr-engine` |
| Image processing engine | **C++** | `engines/cpp/image-processing` |
| Frontend | **TypeScript / JavaScript** | `frontend` |
| Phase 1 Flask API (`hqm`) - compatibility layer, being superseded by Go | Python | `backend` |

## Status
- **Phase 1** (done): Flask API foundation (config, health, MongoDB isolation, logging, tests). Kept as the compatibility reference.
- **Phase 1.1** (done): multi-language architecture and the JSON Lines engine protocol.
- **Phase 2** (done): all planned engine operations, the Go HTTP orchestrator with MongoDB persistence, pipelines A-D, a TypeScript frontend, Docker/Render deployment files.
- **Phase 4** (this): Gemini adapter rewrite (structured output, finish-reason handling, diagnostics), reliable fallback, one four-option MCQ contract, answer-source vs independent-verification model, preserved origins, chunk tracking with resume, simpler teacher screens. **Report, test results and limitations: `docs/PHASE4_REPORT.md`; Bengali deployment guide: `HYBRID_PHASE4_DEPLOYMENT_BN.md` (repository root).**
- **Phase 3**: fully automatic image/PDF -> MCQ workflow, new `mcq-engine`, multi-key AI failover, question bank in MongoDB, Math Class single sign-on and "Hybrid Question Bank", Render Static Site. **Report, test results and limitations: `docs/PHASE3_REPORT.md`.**
  Exact status, test results, known limitations and bugs: **`docs/PHASE2_REPORT.md`**. Deploying to Render + MongoDB Atlas (Bengali, step by step): **`DEPLOYMENT_GUIDE_BN.md`**; audit: `docs/DEPLOYMENT_AUDIT.md`. Quick start: `docs/INSTALL.md`; API: `docs/API.md`; engines: `docs/ENGINE_OPERATIONS.md`.
  Deployment now: Render (Docker backend + Static Site, one Project, root `render.yaml`) and MongoDB Atlas; Math Class stays on PythonAnywhere.

## Layout
```
backend/      Phase 1 Flask API (package hqm) + its tests            -> docs/ARCHITECTURE.md (migration plan)
engines/      go/ python/ cpp/ - independent engines, each with its own build file, tests, README
frontend/     TypeScript project config + typed API contracts
shared/       contracts/ (JSON schemas, examples)  conformance/ (cross-language test suite)
docs/         ARCHITECTURE.md  ENGINES.md  API.md  DEPLOYMENT.md
deployment/   Dockerfile, verify-install.sh, render.flask-legacy.yaml, pythonanywhere_wsgi.py   (the Render Blueprint is ../render.yaml)
.env.example  all variables (copy to .env; never commit .env)
```

## Quick verification (each part is independent)
```bash
# Flask API (Phase 1)
cd backend && pip install -r requirements-dev.txt && python -m pytest
# Contracts + every engine's protocol behaviour
cd shared/conformance && python -m pytest
# Python engines
cd engines/python/pdf-extraction/tests && python -m pytest      # same for ai-engine
# C++ engines (C++17 compiler + CMake >= 3.16)
cd engines/cpp/ocr-engine && cmake -S . -B build && cmake --build build && (cd build && ctest)   # same for image-processing
# Go orchestrator (Go >= 1.22)
cd engines/go/backend-orchestrator && go vet ./... && go test ./tests/
# Frontend (Node 22 verified; >=20 declared)
cd frontend && npm ci && npm run typecheck
```
Details: `docs/ENGINES.md` (protocol, build, dependencies), `docs/DEPLOYMENT.md` (hosting findings).

# Hybrid Question Maker

A separate system inside the Arnab Math Class repository: own code, config, dependencies, MongoDB
database, logs and deployment. Nothing in Math Class imports, reads or depends on this folder.

## Approved language allocation
| Component | Language | Folder |
|---|---|---|
| Backend orchestrator (coordination, concurrency, engine management) | **Go** | `engines/go/backend-orchestrator` |
| PDF extraction engine | **Python** | `engines/python/pdf-extraction` |
| AI engine (LLM integration, generation, reasoning, verification) | **Python** | `engines/python/ai-engine` |
| OCR engine | **C++** | `engines/cpp/ocr-engine` |
| Image processing engine | **C++** | `engines/cpp/image-processing` |
| Frontend | **TypeScript / JavaScript** | `frontend` |
| Phase 1 Flask API (`hqm`) - compatibility layer, being superseded by Go | Python | `backend` |

## Status
- **Phase 1** (done): Flask API foundation (config, health, MongoDB isolation, logging, tests). Kept as the compatibility reference.
- **Phase 1.1** (done): multi-language architecture and the JSON Lines engine protocol.
- **Phase 2** (this): all planned engine operations, the Go HTTP orchestrator with MongoDB persistence, pipelines A-D, a working TypeScript frontend, Docker/Render/Cloudflare deployment files.
  Exact status, test results, known limitations and bugs: **`docs/PHASE2_REPORT.md`**. Deploying to Render + MongoDB Atlas (Bengali, step by step): **`DEPLOYMENT_GUIDE_BN.md`**; audit: `docs/DEPLOYMENT_AUDIT.md`. Quick start: `docs/INSTALL.md`; API: `docs/API.md`; engines: `docs/ENGINE_OPERATIONS.md`.
  Not started (later phases): question editor, approval dashboard, Math Class integration, question-bank management.

## Layout
```
backend/      Phase 1 Flask API (package hqm) + its tests            -> docs/ARCHITECTURE.md (migration plan)
engines/      go/ python/ cpp/ - independent engines, each with its own build file, tests, README
frontend/     TypeScript project config + typed API contracts
shared/       contracts/ (JSON schemas, examples)  conformance/ (cross-language test suite)
docs/         ARCHITECTURE.md  ENGINES.md  API.md  DEPLOYMENT.md
deployment/   render.yaml (Phase 1 Flask, legacy), pythonanywhere_wsgi.py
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

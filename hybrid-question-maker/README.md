# Hybrid Question Maker 2.0 - Phase 2.1

Part of the Math Class project. Math Class itself (PythonAnywhere) is unchanged except for the Indian Standard Time fix (`docs/PHASE2_IST_TIMEZONE.md`); this folder is the separate Hybrid Question Maker (HQM)
service that runs on Render and is opened by the teacher from the Math Class dashboard.

> **Status: Phase 2.1 - multi-provider AI (Gemini, OpenAI, Groq) with per-provider key rotation and configurable fallback, plus the bug fixes and
> hardening found in the Phase 2 audit.** Everything below about Phase 2 still holds; Phase 2.1 changes *who writes the questions*, not how they are
> validated, verified or stored. Start with `docs/PHASE2_1_ARCHITECTURE.md`; deploy with `docs/PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md` (Bengali).
> What was fixed: `docs/PHASE2_1_BUGFIX_REPORT.md`. What was tested (and what was not): `docs/PHASE2_1_TEST_RESULTS.md`, `docs/PHASE2_1_KNOWN_LIMITATIONS.md`.
>
> **Phase 2 of 5 - question generation, verification, academic categories, question sets, tests and Indian Standard Time.**
> The teacher selects class, subject, chapter, optional topic, difficulty 1-10 and a number; Go orchestrates AI generation (Python: Gemini, OpenAI or Groq) and
> independent Rust + C++ verification, and saves numbered Question Sets with a teacher answer key and a test mode. Upload/OCR, sorting/
> classification workflows, bank import and exam export are **not** part of this phase.
> Read `docs/PHASE2_IMPLEMENTATION_REPORT.md` first, then `PHASE2_ARCHITECTURE.md`; deployment (Bengali): `docs/PHASE2_DEPLOYMENT_BN.md`.
> (The Phase 1 text below is kept for history; where it says "no generation / no verification" it describes Phase 1.)

## Layout

```
hybrid-question-maker/
├─ frontend/                    plain HTML + CSS + JavaScript (ES modules, no framework, no TypeScript)
├─ backend/go-orchestrator/     GO: the only controller - API, auth, config, database, engine manager, scheduler, contracts, logging, security
├─ engines/                     child processes of Go; each has an engine.json manifest
│  ├─ python/gemini-engine      Python  - AI question writer: Gemini / OpenAI / Groq adapters, key pools, fallback (the name is kept for deployment compatibility)
│  ├─ rust/answer-verification  Rust    - verification logic / data validation (Phase 1: lifecycle + health)
│  ├─ cpp/answer-verification   C++     - independent verification algorithms (Phase 1: lifecycle + health)
│  ├─ java/question-export      Java    - formatting/export utilities (Phase 1: lifecycle + health)
│  └─ assembly/optimized-routines  Assembly - future low-level routines (Phase 1: an ABI probe only; not linked anywhere)
├─ shared/contracts/            JSON Schemas + examples of the Go <-> engine protocol (v2)
├─ deployment/                  Dockerfile (Go + 4 engines), build-engines.sh   (the Render Blueprint is /render.yaml at the repository root)
├─ docs/                        PHASE1_*.md reports and the Bengali setup/deployment guides
├─ tests/                       run-all.sh, conformance suite, Math Class / legacy-database checks
├─ .env.example                 every environment variable, by category
└─ README.md
```

Languages and responsibilities: Go orchestrates everything; Python = AI question writing (Gemini, OpenAI, Groq); Rust + C++ = independent answer verification;
Java = export utilities; JavaScript/HTML/CSS = frontend; JSON = the only protocol between Go and the engines. There is no C engine and no TypeScript.

## Documentation

| Document | Contents |
|---|---|
| [`docs/PHASE2_1_ARCHITECTURE.md`](docs/PHASE2_1_ARCHITECTURE.md) | Phase 2.1: provider architecture, fallback, resume, recovery, security model, how to add a provider |
| [`docs/PHASE2_1_PROVIDER_CONFIGURATION.md`](docs/PHASE2_1_PROVIDER_CONFIGURATION.md) | Every AI variable, each adapter's wire format, error-handling table, health report |
| [`docs/PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md`](docs/PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md) | (Bengali) keys, default provider, fallback, models, verification, diagnosing errors, Render deploy |
| [`docs/PHASE2_1_BUGFIX_REPORT.md`](docs/PHASE2_1_BUGFIX_REPORT.md) | Every defect found and fixed, with proof and the audit's real scope |
| [`docs/PHASE2_1_TEST_RESULTS.md`](docs/PHASE2_1_TEST_RESULTS.md) | Actual test results; mocked vs live; environment limits |
| [`docs/PHASE2_1_KNOWN_LIMITATIONS.md`](docs/PHASE2_1_KNOWN_LIMITATIONS.md) | What is not verified or not covered |
| [`docs/PHASE1_REPORT.md`](docs/PHASE1_REPORT.md) | What was done, **actual test results**, remaining issues, acceptance checklist |
| [`docs/PHASE1_ARCHITECTURE.md`](docs/PHASE1_ARCHITECTURE.md) | Go orchestration, engine protocol, API, language responsibilities, decisions to review |
| [`docs/PHASE1_PRESERVED_COMPONENTS.md`](docs/PHASE1_PRESERVED_COMPONENTS.md) | Math Class, SSO, MongoDB, Gemini, Render: what was kept and how it was verified |
| [`docs/PHASE1_DELETED_FILES.md`](docs/PHASE1_DELETED_FILES.md) | Every removed file with the reason (generated from a tree comparison) |
| [`docs/PHASE1_DATABASE_REPORT.md`](docs/PHASE1_DATABASE_REPORT.md) | Database name, collections, indexes, ownership, migration notes |
| [`docs/PHASE1_ENV_SETUP_BN.md`](docs/PHASE1_ENV_SETUP_BN.md) | (Bengali) environment variables: what, where, how to verify |
| [`docs/PHASE1_DEPLOYMENT_BN.md`](docs/PHASE1_DEPLOYMENT_BN.md) | (Bengali) Render deployment step by step |
| [`shared/contracts/README.md`](shared/contracts/README.md) | The JSON request/response/error contracts |

## Run and test locally

Requirements: Go 1.22+, Rust (cargo), cmake + g++, JDK 17+, Python 3.10+, Node 20+ (nasm optional, for the assembly probe).

```sh
deployment/build-engines.sh          # build every component and run each one's own tests
tests/run-all.sh                     # everything, with a summary table
# with a MongoDB and the original ZIP available, the full evidence run:
HQM_TEST_MONGODB_URI=mongodb://127.0.0.1:27017 HQM_ORIGINAL_ZIP=/path/to/Math-class_updated_with_notification_improvements.zip tests/run-all.sh
```

Start a local server without MongoDB (development only):

```sh
cd backend/go-orchestrator && go build -o bin/hqm-orchestrator ./cmd/hqm-orchestrator
HYBRID_ENV=development HYBRID_STORE=memory HYBRID_AUTH_DISABLED=1 ./bin/hqm-orchestrator serve     # http://localhost:8080/api/v1/health
cd ../../frontend && node scripts/build.mjs && npx --yes serve dist                                    # any static file server works
```

If `proxy.golang.org` is unreachable from your machine, `backend/go-orchestrator/go.sandbox.mod` resolves the same module versions through GitHub:
`GOFLAGS=-modfile=go.sandbox.mod GOPROXY=direct GONOSUMDB='*' go build ./...` (never needed on Render).

## Rules that hold for every later phase

1. Go is the only orchestrator; an engine only answers requests that Go sends.
2. Engines exchange JSON only, validated against `shared/contracts`.
3. The existing MongoDB database is never dropped or rewritten; migrations are additive, documented and explicitly approved.
4. Math Class is changed only when a phase explicitly says so.

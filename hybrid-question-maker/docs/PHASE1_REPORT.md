# PHASE 1 - Report (Hybrid Question Maker 2.0 - Foundation)

**Result: Phase 1 is implemented and every automated check that could be run here passes.** Three things could *not* be done in this environment
(Docker image build, deployment to Render, a run against MongoDB Atlas itself) - see section 6. Phase 2 was not started.

## 1. What was done

1. Inspected the whole upload before changing anything; classified all 228 old HQM files and the 224 Math Class files (`PHASE1_DELETED_FILES.md`, `PHASE1_PRESERVED_COMPONENTS.md`).
2. Removed the old HQM implementation: PDF/image upload, OCR, PDF extraction, image processing, old extraction/parsing, AI pipeline and prompt orchestration, job queue,
   one-process-per-request runner, legacy Flask backend, old TypeScript/Vite frontend, obsolete docs and a duplicate/legacy Render config. 203 files removed, 25 ported/replaced.
3. Built the new architecture: **Go orchestrator** (Engine Manager, Scheduler, contracts, database layer, API, security, logging), four engines (**Python, Rust, C++, Java**) speaking
   protocol v2, an **Assembly** probe module, JSON Schemas with examples, a **plain JavaScript** frontend, Dockerfile + the single authoritative `render.yaml`, `.env.example`, Bengali guides.
4. Preserved Math Class, the Teacher SSO contract, the MongoDB connection/database/collections/indexes, the Gemini settings, the Render service names and the Question Bank API used by Math Class.
5. Stopped at the phase boundary: no generation, verification algorithm, sorting, classification, review, approval or bank import.

## 2. Test and build results (all actually executed)

Command: `HQM_TEST_MONGODB_URI=mongodb://127.0.0.1:27017 HQM_ORIGINAL_ZIP=<upload>.zip tests/run-all.sh` → **exit code 0, 14 of 14 steps PASS, 0 skipped.**

| Step | Result |
|---|---|
| `gofmt`, `go vet`, `go build` (Go 1.22.2) | clean |
| Go tests, all packages, **with `-race`**, real MongoDB 7.0.34, real engines | **76 test results passed, 0 failed, 0 skipped** (tests + subtests; includes 5 SSO token unit tests) |
| Rust engine (cargo 1.75, release build, `--locked`) | build ok, 4 tests passed |
| C++ engine (g++, `-Wall -Wextra -Wpedantic`, CMake/ctest) | build with zero warnings, tests passed |
| Java engine (JDK 21 with `--release 17`, `-Xlint:all -Werror`) | build ok, all checks passed |
| Python engine (pytest) | 7 passed |
| Assembly probe (NASM) | assembles, links, ABI check ok |
| **Conformance: the same 21-message battery against all 4 engine binaries**, validated with Python `jsonschema` | **114 passed** |
| Frontend build (`node scripts/build.mjs`) | ok (11 files in `dist/`) |
| Frontend tests (Node 22 + jsdom): unit, DOM states, **real Go binary + 4 real engines** | **24 passed** |
| Math Class unchanged, byte-for-byte vs the upload | **221 of 224 files identical**; the other 3 are the deliberate changes |
| **Old database → new backend** (`legacy_database_compat.py`) | 15 indexes and 7 documents compared: nothing lost or changed |

Not in that table, run separately: a boot of the compiled orchestrator in **production mode** from a directory laid out exactly like the Docker image, against real MongoDB
(ready, four engines ready, `SIGTERM` leaves no orphan engine processes); idle memory measured at about 69 MB for the orchestrator plus four engines.

### 2.1 The brief's required tests, one by one

**Integration tests**

| Required | Evidence |
|---|---|
| Math Class remains unchanged | `verify_math_class_unchanged.py`: 221/224 byte-identical, only `render.yaml` (rewritten) and two obsolete HQM deployment guides (deleted) differ. Math Class's own suite gives the **same result on the original and on the new tree** (section 3). |
| Teacher can access the HQM entry point | Math Class's own `tests.test_hybrid` (14 tests: launch redirect, launch token, CSP, bank page, import, images) passes on both trees (with a stand-in fixture, section 3); a token from Math Class's real signer signs in through the real frontend code against the real Go binary (Node integration test). **Not tested:** a real browser click on the deployed sites. |
| Existing SSO compatibility | Tokens minted by Math Class's own `make_launch_token` are accepted (Node test, `legacy_database_compat.py`); replay refused; replay refused after a backend restart (nonce persisted in Mongo); expired/wrong audience/issuer/long-lived/forged tokens refused (Go API tests). |
| Go backend starts | Integration tests start it (in-process and as the real binary); production-mode boot from the image layout. |
| MongoDB connection works | Real `mongod` 7.0.34: connect, ping, safe init, store, restart. |
| Database name and existing collections detected | `TestMongoDetectsDatabaseNameAndExistingCollections`; `/system/status` shows them (also in the legacy compatibility run). |
| Gemini configuration loaded without generation requests | Go validates it; the Python engine counts keys and reports `api_requests_made: 0`; `/system/status` shows `requests_made: 0`; the engine has no HTTP client (test) and no code in the repo references a Gemini/AI endpoint (test). |

**Engine foundation tests**

| Required | Evidence |
|---|---|
| Engine Manager initialises | `TestManagerInitialisesEmptyAndReportsNothing` |
| Registration interfaces | `TestRegistrationInterface`, `TestDiscoverFindsManifestsAndReportsBrokenOnes` (duplicates, future operations, missing lifecycle ops, protocol v1 all refused) |
| Health-check interfaces | lifecycle, degraded, crash, timeout, bad/wrong answers (`engine_manager_test.go`); `/health/ready` tells the truth (`TestLivenessAndReadiness`) |
| JSON contracts pass validation | all documented examples validate; schemas load; `TestInvalidMessagesAreRejected` |
| Invalid JSON is rejected | every engine answers `invalid_json` (conformance); the Go side rejects non-contract lines (`invalid_engine_response`) |
| Engine failures are reported correctly | crash → `engine_crashed`, hang → `engine_timeout` + kill, impostor/wrong id → `invalid_engine_response`, speaks-first → rejected, stubborn → killed, crash loop → restart limit |
| No engine can independently orchestrate another | no channel exists; only the Scheduler calls `Execute`; engine sources contain no process/socket code and never name another engine; only the Gemini engine receives Gemini settings (all static tests) |

**Frontend tests**

| Required | Evidence |
|---|---|
| Builds | `node scripts/build.mjs` (syntax-checks every script, checks references, refuses upload controls) |
| Communicates with Go | Node test against the real compiled backend |
| Backend connection errors handled | unreachable at start (retry keeps the unused token), unreachable later (stale-data banner), real connection failure when the backend process is killed, timeout |
| Authentication-aware access | no session → "Sign in through Math Class"; reused link; 401 mid-session ends the session; sign-out; token removed from the address bar before the request |

**Safety tests**

| Required | Evidence |
|---|---|
| No collection dropped | source scan: no `Drop*`, `RenameCollection`, `$out`, `$merge`; real-Mongo tests show collections/indexes/documents unchanged after repeated init |
| No unnecessary Math Class modification | byte comparison |
| No credentials exposed | repository scan for keys/URIs/private keys; `.env` forbidden, `.gitignore`; `.env.example` has no values; errors and logs redact secrets; `/system/status` contains no secret |
| No obsolete upload workflow active | old directories asserted absent; no upload/OCR/job terms outside docs and guards; `/jobs…` endpoints answer 404 |
| No AI generation runs | scheduler rejects every business operation with `phase_boundary` before contacting an engine; engines reject them too; no outbound HTTP code |

## 3. Math Class test suite - honest note

The upload does **not** contain `tests/fixtures/legacy_007_schema_only.db`, which Math Class's test helpers copy. Without it, unittest discovery reports 27 errors (40 tests run), **identically on the
original and on the new tree**, so this is not caused by Phase 1. To still get a before/after comparison, I ran both trees in throw-away copies with a stand-in fixture
(a database created by Math Class's own `init_db()`; never added to the deliverable): **372 tests, the same 1 failure and 3 errors on both** (four legacy-data tests that need the real fixture),
and `tests.test_hybrid` (the HQM integration) **14/14 OK on both**. Please run Math Class's suite with your real fixture file to be sure.

## 4. Acceptance conditions of the brief

1. **Deleted files:** `PHASE1_DELETED_FILES.md` (all 228 old HQM files accounted for, with reasons; plus 3 root files).
2. **Preserved files and components:** `PHASE1_PRESERVED_COMPONENTS.md`.
3. **Folder structure:** README and `PHASE1_ARCHITECTURE.md` (target tree followed; additions: `internal/questionbank`, `deployment/`, and `tests/` for the cross-language suites).
4. **Go orchestration:** `PHASE1_ARCHITECTURE.md` section 3.
5. **Language responsibilities:** section 2 of the same document.
6. **MongoDB compatibility:** confirmed by the old-database test and the real-Mongo tests (`PHASE1_DATABASE_REPORT.md`).
7. **SSO compatibility:** confirmed with Math Class's own signer.
8. **Math Class not unnecessarily modified:** confirmed (3 of 224 files differ, all HQM deployment files).
9. **Actual results:** section 2.
10. **Remaining issues:** section 6.

## 5. Deviations and decisions you should review

1. **The Question Bank API stays** (`/questions…`, `/question-sets…`). Math Class's bank page (not modified) calls it; removing it would break Math Class. Its edit validation lived in the removed Python `mcq-engine`,
   so it was **ported to Go** and verified against 51 golden vectors produced by the original Python (same results and same duplicate-protection hashes). This is the only non-foundation business logic left.
   If you prefer to retire the bank page's editing in Phase 1, tell me; it is isolated in `internal/questionbank` and `internal/api/bank.go`.
2. **`hqm_jobs` is untouched** (data kept, code gone, collection not created on a fresh database).
3. **Gemini provider code and key rotation were removed** (they belonged to the old pipeline); only the connection settings were kept. Phase 2 rebuilds the client in the Python engine.
4. **Assembly module contains one ABI probe routine** instead of nothing, to prove the toolchain; documented as a probe, not linked or built by deployment.
5. **The frontend keeps the historical `VITE_*` variable names** so your Render dashboard values keep working, although Vite is gone.
6. **New variable `HYBRID_FRONTEND_URL` on the API** (same name and value as already in Math Class's `.env`); its origin is added to CORS automatically. Optional but recommended.
7. **Obsolete variables dropped from the Blueprint** (uploads, job/worker, OCR/PDF, AI-provider routing). Leftovers in the dashboard are ignored.
8. `frontend/package-lock.json` is new and intentional (pins the one dev dependency, `jsdom`, used by tests; the production build has no dependencies).

## 6. Remaining issues and limitations (honest list)

- **Docker image not built.** No Docker in this environment. Every component was built and tested separately; the Go server was started from a directory with the image's exact layout. The first Render build is the first real test of `deployment/Dockerfile`
  (base-image tags `golang:1.22-bookworm`, `rust:1.82-slim-bookworm`, `eclipse-temurin:17-jdk-jammy`, `python:3.12-slim-bookworm` were chosen but not pulled). Build time on Render's free plan is unknown.
- **Nothing was deployed** and no live service, Render setting or Atlas database was touched or inspected. **MongoDB Atlas itself was not tested** (tests used a local MongoDB 7.0.34); the live database name/URI are in your dashboard and unknown to me (`PHASE1_DATABASE_REPORT.md` section 1 says how to confirm).
- **Frontend was tested with jsdom and Node, not in a real browser**, and not on the deployed sites (no screenshots).
- **`go.sum` / `go mod tidy`:** builds here used `go.sandbox.mod` (same versions, fetched from GitHub because `proxy.golang.org` is unreachable). The real `go.mod` differs only by `golang.org/x/text v0.22.0` being a direct requirement; `go.sum` already holds its hash, but I could not run the build against the real proxy. Run `go mod tidy && go build ./...` once on a connected machine.
- **A concurrency bug was found and fixed during testing** (reading an engine's output pipe while `cmd.Wait` could close it: a crashed engine could be reported as an invalid response). It appeared once under the load of the full `-race` run; after the fix 40 stress repetitions under `-race` and the final full run pass.
  The two regression tests I added assert the correct behaviour but **could not reproduce the old failure deterministically**, so they are not proof the old bug would be caught.
- Math Class's own suite could not run unmodified because of the missing fixture (section 3).
- Phase 1 task history is in memory (last 100 per owner); a restart clears it. Persistent task/job records are a Phase 2 design decision.
- Engines are single-threaded request/response processes; concurrency per engine and streaming are not part of Phase 1. Windows is not a supported runtime for the orchestrator's process handling.
- `HYBRID_ENGINES_AUTOSTART=0` leaves engines stopped and the service reports "not ready" by design.

## 7. Before you deploy (summary of `PHASE1_DEPLOYMENT_BN.md`)

1. Keep a copy of the original ZIP. Do not change `HYBRID_MONGODB_URI`, `HYBRID_DATABASE_NAME`, `HYBRID_SSO_SECRET`, `HYBRID_TEACHER_ID`.
2. Push, let Render rebuild both services (same names), set `HYBRID_FRONTEND_URL` and check the `<== URL` lines of `render.yaml`.
3. Verify `/api/v1/health`, `/api/v1/health/ready`, then open Hybrid Question Maker from the Math Class dashboard and check the Database, Gemini and Engines cards.

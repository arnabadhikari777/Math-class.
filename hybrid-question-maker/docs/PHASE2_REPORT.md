# Phase 2 - Final verification report

Date of verification: 2026-12-04. Environment: Ubuntu 24.04 sandbox (Go 1.22.2, g++ 13.3, OpenCV 4.6.0, Tesseract 5.3.4, Leptonica 1.82, Python 3.12.3, Node 22).
Everything below was actually run unless it is listed under "Not verified". Nothing in the Math Class project (everything outside `hybrid-question-maker/`) was changed - verified by a recursive diff against the uploaded ZIP.

## 9. Exact Phase 2 completion status
**Code-complete and locally verified; deployment NOT verified.** Every requirement in the Phase 2 brief has an implementation with tests that pass here, except that the Docker image, Render, a static host (Render Static Site since Phase 3),
a real MongoDB server, real LLM providers and a real browser were not available/used (details in sections 6-8). It is therefore *not* accurate to call Phase 2 "fully tested end to end in production conditions".

## 1. Implemented features
**Go orchestrator** (`engines/go/backend-orchestrator`): HTTP server; `GET /health`, `/health/ready` (database + every engine pinged), `/internal/ping`; `POST/GET /jobs`, `GET /jobs/{id}`, `/jobs/{id}/result`, `/jobs/{id}/files/{ref}`, `POST /jobs/{id}/cancel|retry`; `GET /engines`;
envelopes/headers/error codes identical to Flask for the Phase 1 endpoints (parity tests); API-key authentication with `user`/`admin` roles and per-owner job isolation; CORS allow-list; request ids; structured JSON logs; per-key rate limit; MongoDB persistence (official Go driver, `hqm_jobs`, same isolation guard as Flask);
background jobs with worker slots, progress with per-step table, cancellation, engine retries with backoff and per-engine concurrency limits, job timeout, heartbeat-based orphan recovery, panic isolation; secure work directory (0700, content-sniffed uploads, no client paths, traversal/symlink checks, TTL cleanup, file download only for registered outputs).
**Pipelines** A (normal PDF), B (scanned PDF), C (image), D (AI on structured content/text) plus `auto`, all coordinated by Go over the JSON Lines protocol; engines never call each other.
**pdf-extraction**: `extract_text` (per page, positions/fonts, metadata, TOC, streamed output), `extract_pages` (PNG render), `extract_images`; scanned/blank/garbled-text-layer detection; pypdf text fallback; encrypted/oversize/corrupt handling.
**image-processing**: `preprocess_image` (grayscale, denoise, rotate, upscale/downscale, deskew, CLAHE, binarise, text-region and figure-region preparation), `crop_regions`, `detect_diagrams`; source preserved.
**ocr-engine**: `recognize_text` (Bengali, English, mixed; lines/words/confidence/bbox/uncertain; regions; orientation via OSD), `recognize_math` (honest approximation with status and preserved source crops).
**ai-engine**: provider adapters (OpenAI-compatible incl. OpenRouter/Ollama/vLLM, Anthropic, Gemini, offline `local`), config-only switching, fallbacks, retries/timeouts, schema validation with one repair attempt, sympy cross-checks, `list_models`.
**Frontend**: upload (multi-select, drag and drop, content validation), options, upload and job progress, step table, engine status, preview (PDF text, OCR with uncertain-word highlighting, page images, maths flags, figure crops, AI result), page selection, error display, retry/cancel.
**Contracts/deployment**: updated `job.schema.json`, new `structured-content.schema.json`, manifest `env_passthrough`; Dockerfile, `verify-install.sh`, `render.yaml`, `_headers`; docs (`API`, `ENGINES`, `ENGINE_OPERATIONS`, `INSTALL`, `DEPLOYMENT`, `TESTING`).

## 2. Files created and modified
44 files modified, 80 created (complete list: `docs/PHASE2_FILES.md`; about 14,800 lines in those files). Highlights - created: all Go packages `config/api/service/workspace` and Mongo store, `engines/cpp/*/src/{image,ocr}_engine.cpp` + headers, `engine_util.hpp`, Python `analysis/workdir` and the whole `ai_engine` provider/router/validation/mathcheck code, frontend `src/app.ts`, `ui/*`, `validation.ts`, tests, `shared/fixtures/*`, `shared/conformance/test_api_parity.py`, deployment files, docs.
Modified: engine manifests (versions, operations), `engine_protocol.hpp`/`protocol.py` (additive: results with refs/warnings, clean errors, sorted `describe`), Go runner/manager/jobs/contract, schemas, conformance test, Flask `database/init.py` (adds the `hqm_jobs` collection), docs, README, `.env.example`, `.gitignore`. The old `deployment/render.yaml` was renamed `render.flask-legacy.yaml`.

## 3. Language-wise implementation report
| Language | Components | Size (non-test code, approx.) |
|---|---|---|
| Go | orchestrator (api, service, jobs, workspace, config, runner, registry; includes Phase 1.1 code) | ~4,000 lines |
| Python | pdf-extraction (~530), ai-engine (~1,160) | ~1,700 lines |
| C++ | image-processing and ocr-engine sources (~780) plus the protocol/util headers (duplicated per engine by design) | ~780 lines + headers |
| TypeScript | frontend app, API client, validation, preview | ~830 lines |
Forbidden substitutions were avoided: Go orchestrates; Python does PDF extraction and AI; C++ does OCR and image processing.

## 4. Engine-wise test results (all executed here)
| Engine | Result |
|---|---|
| pdf-extraction | 13 pytest tests pass (+ protocol tests) - real PDFs: English, exact Bengali layer, garbled Bengali layer, scanned/blank, selection, images, errors, traversal, subprocess JSON Lines |
| ai-engine | 23 pytest tests pass - real local HTTP servers for the 3 wire formats, retries, timeouts, 401 no-retry, fallback, repair, symbolic cross-check, key hygiene, injection-safe parsing |
| image-processing | CTest 2/2 - protocol + operations (skew detected within 0.7 degrees of the true 4 degrees, diagram count 3 and 0, crops exact size, source hash unchanged, blank image, path/format errors) |
| ocr-engine | CTest 2/2 - real Tesseract: English 93% similarity on the maths image text, mixed Bengali+English 94% similarity (mean confidence 91), rotated page corrected by OSD, uncertain words flagged, maths statuses honest, language/param/file errors |
Measured weaknesses are listed in section 7 (they are real: e.g. Bengali conjunct `ক্লাস` was read as `কাস`).

## 5. Integration test results
- Go: **51 tests pass, 0 fail, 0 skipped** (`go vet` and `gofmt` clean): config (14 unsafe settings rejected without leaking values), workspace/uploads, auth/ownership/rate limit/CORS, cancel/queue/retry/expiry, API envelopes, **pipelines A, auto, B, C, maths, diagrams, D (standalone, chained, on files), failure handling and retry - all with the four real engines**, and the Mongo store.
- Mongo: store and end-to-end-with-persistence tests pass against **FerretDB 1.24.2** (MongoDB wire protocol, SQLite backend), repeatedly. Not real MongoDB (see 6).
- Conformance + parity: **28 pass** - schemas/examples, every engine speaks the protocol (clean failure for every operation without input), **Go vs Flask parity for 11 request cases** against the real Go binary.
- Flask (Phase 1): 37 pass, unchanged behaviour.
- Frontend: **17 pass** (typecheck clean) = 11 unit/DOM tests (content-based validation on real fixture bytes, page-spec parsing, XSS safety, rendering) + 6 end-to-end tests of the real client against a running Go server with real engines (upload Bengali+English scan, scanned PDF with page selection, AI step, failed job + retry, wrong key, user isolation, server-side validation errors). `npm run build` succeeds (22 kB JS).
- `deployment/verify-install.sh`: all checks pass on the dev machine.

## 6. Deployment readiness
Ready to *attempt*: `Dockerfile`, `.dockerignore`, `render.yaml`, `verify-install.sh` (the Docker build fails if a binary, library, OCR language or Python dependency is missing), static-host headers/config, documentation.
**Not verified:** Docker was not available - the image was never built (package names were checked with `apt-cache`; expect possible small fixes on the first build); Render runtime, Atlas connectivity, a static host (Render Static Site since Phase 3) build/CSP were never run; `go.sum` is not committed (the Dockerfile runs `go mod tidy` when it is missing; the sandbox could only resolve the MongoDB driver through GitHub mirrors, kept in `go.sandbox.mod`).
Operational facts: one instance only (see 7); free Render instances sleep and have 512 MB RAM (start with `HYBRID_MAX_JOBS=1`); the work directory is ephemeral.

## 7. Known limitations
**Accuracy (measured or inherent)**
- Bengali OCR uses the standard *fast* Tesseract models: on the synthetic mixed image 94% character similarity, dropped conjuncts and misread digits. Only synthetic images were evaluated - **no real scanned exam papers**. Better data (`tessdata_best`) is supported via `HQM_TESSDATA_DIR` but untested here.
- **Mathematics is not recognised**: no equation model; `x^2+5x+6=0` was read as `x42 +5x +6=0` and flagged `uncertain`. Fractions/roots/sums/stacked layouts are `unsupported`. `latex` is always null and everything needs review.
- Diagram detection and text-region detection are heuristics tested on synthetic shapes; small or text-like figures can be missed; figure coordinates are in processed-image space.
- Garbled-text detection uses character ranges. It catches unmapped-glyph output (verified) but **not legacy-font Bengali PDFs (Bijoy/Sutonny style) that extract as plausible Latin gibberish** - those would be trusted as normal text unless the user picks pipeline B. Column/reading order is whatever PyMuPDF returns.
- Skew correction is verified for small angles; 90/180 degree rotation relies on OSD (`auto_orient`, on by default only for images), which can be wrong on short text.
**AI**
- Providers were tested against local fake servers that speak the wire formats - **never against the real OpenAI/Anthropic/Gemini services** (no keys). Default model names may be outdated: set `AI_<NAME>_MODELS`. LLM answer quality, JSON compliance and prompt-injection resistance are unmeasured. The `local` provider only solves simple one-variable equations/arithmetic and template questions.
- LLM-generated answers are not verified; the API says so.
**Architecture / operations**
- Jobs run inside the process that accepted them: no horizontal scaling; cancel, rate limit and engine-health cache are per instance; uploaded files live on that instance's disk (after a restart `retry` answers 410 *gone*). Orphaned jobs are failed (`interrupted`, retryable) by the next start after 3 minutes without heartbeat.
- AI-text jobs cannot be retried (the text is not stored); per-job `steps` are stored whole on every progress write (fine for tens of pages, heavy for hundreds).
- No TLS inside the service (platform terminates it), no per-IP limits, API keys are static (no rotation UI), the frontend keeps the key in `sessionStorage`.
- **Licensing:** PyMuPDF is AGPL-3.0 (or commercial). Running it inside a network service has AGPL consequences for the project; review before public deployment (pypdf is a permissive alternative with weaker layout/rendering support).
- Frontend was never opened in a real browser (no visual, drag-and-drop or accessibility check); Bengali display depends on the viewer's fonts.

## 8. Remaining bugs / open issues
No failing test. Open issues found but not fixed:
1. Real MongoDB atomicity of concurrent status transitions is asserted only when the server is real MongoDB; against FerretDB the test runs a sequential variant (FerretDB's SQLite handler showed several concurrent "winners" in earlier runs). FerretDB also crashed on creating two indexes in one command, so indexes are created one by one (valid for MongoDB too).
2. Tesseract prints `Invalid resolution 0 dpi` and Leptonica prints decode errors to the engine's stderr (harmless noise; the orchestrator does not log engine stderr).
3. `recognize_math` and `detect_diagrams` thresholds were tuned on the synthetic fixtures only.
4. The Dockerfile and Render blueprint are unbuilt/unrun (see 6).
5. A job whose heartbeat is stalled for 3+ minutes (for example a machine suspended and resumed) can be failed by another instance's start-up even though it is still running.

## Findings fixed during verification (kept for transparency)
Manager kept a stale error after a retry succeeded (caught by the Phase 1.1 retry test) - fixed; a file reference such as `jobs/<id>/../../x` was accepted by the single-operation job API (path escape) - fixed and tested; text-only pages with a small embedded image were classified `blank` instead of scanned - fixed; chained AI jobs returned the source job's result - fixed (content is copied into the new job); `describe` ordering differed between C++ and Python engines - fixed; restart recovery would have failed another live instance's jobs during a rolling deploy - fixed with heartbeats and a stale cutoff.

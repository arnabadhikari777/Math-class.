# Engines

Language allocation, folders and responsibilities: see `docs/ARCHITECTURE.md`. This file defines how
engines talk, how to build them, and what they may do in Phase 2.

## Communication: JSON lines over stdin/stdout (protocol version 1)
- Chosen over HTTP/FFI/queues because it needs no network, ports or extra services, works for every language, and the
  orchestrator can enforce timeouts by killing the process. HTTP services, FFI, Redis or Kafka are **not** used.
- Orchestrator -> engine: one JSON object on one line on **stdin** (`engine-request.schema.json`), then closes stdin.
- Engine -> orchestrator: exactly **one** JSON object on one line on **stdout** (`engine-response.schema.json`). Logs go to **stderr** only.
- Exit code 0 even when the response is a failure; non-zero or no output = crash (retryable).
- Engines read lines until EOF, so a future long-lived worker mode needs no protocol change (the orchestrator uses one process per request today).
- Fields: `request_id` (new per attempt), `job_id` (stable across retries), `engine{name,version}`, `operation`, `input.refs/params`,
  `status` (`succeeded|failed`) + `ok`, `data`, `output_refs`, `error{code,message,retryable,details}`, `metadata{started_at,duration_ms,warnings}`.
- Large data (PDFs, images, page text) is passed **by reference** (`kind: file`, path relative to the shared work directory), never inline. Inline data is capped at 1 MiB; the orchestrator caps a response at 16 MiB.
- The orchestrator passes engines only `PATH, HOME, LANG, LC_ALL, TMPDIR, TEMP, TMP, SYSTEMROOT` plus the manifest `env`, so its secrets do not leak to engines. Provider keys for `ai-engine` are forwarded only through its manifest `env_passthrough` list.
- Standard error codes: `invalid_json`, `invalid_request`, `unsupported_protocol`, `unknown_operation`, `not_implemented` (planned, not callable),
  `internal_error` (retryable). Orchestrator-side: `engine_timeout` and `engine_crashed` (retryable), `invalid_engine_response`, `response_too_large`, `cancelled`.
- Retries: only when `retryable` is true; default 3 attempts, exponential backoff 200 ms -> 5 s.

`envelope.schema.json` (API `ok/data/error`) is unchanged from Phase 1; the engine response uses the same `ok/data/error`
meaning and adds identity, status and metadata, so no existing API test or client is affected.

## Discovery: `engine.json`
Every engine folder holds a manifest (`engine-manifest.schema.json`): `name`, `version`, `language`, `protocol_version`,
`operations` (callable now), `planned_operations` (informational), `command` (argv; a first element containing `/` is relative to the
manifest folder), optional `env`, `env_passthrough`, `timeout_ms`, `max_concurrency`. The orchestrator scans the engines directory (skipping `build`, `bin`, `node_modules`, `.venv`),
rejects invalid or duplicate manifests and refuses any operation not listed in `operations` before starting a process.
Adding an engine = adding a folder with a valid `engine.json`; the conformance suite then covers it automatically.

## The four engines (Phase 2: all planned operations implemented)
| Engine | Language | Operations | Library |
|---|---|---|---|
| `pdf-extraction` | Python | `extract_text`, `extract_pages`, `extract_images` | PyMuPDF (pypdf only as text-only fallback for files PyMuPDF cannot open) |
| `ai-engine` | Python | `understand_question`, `generate_questions`, `reason_math`, `verify_answer`, `list_models` | stdlib HTTP adapters + sympy |
| `ocr-engine` | C++ | `recognize_text`, `recognize_math` | Tesseract C++ API + Leptonica |
| `image-processing` | C++ | `preprocess_image`, `crop_regions`, `detect_diagrams` | OpenCV (core, imgproc, imgcodecs, photo) |
Per-operation parameters and results: `docs/ENGINE_OPERATIONS.md`. `planned_operations` is now empty for every engine.

## Additive protocol features (still protocol v1)
- `output_refs` and `metadata.warnings` are filled by engines (they were always allowed by the schema); file refs carry `sha256` and `size_bytes`.
- Python handlers may return `EngineResult(data, output_refs, warnings)` or raise `EngineError(code, message, retryable, details)`; C++ handlers return `Result` or throw `EngineError`.
  The wire format did not change. `describe` lists operations sorted in every language.
- The orchestrator exports `HYBRID_WORK_DIR` to every engine (all file refs are relative to it; engines refuse absolute paths, `..` and symlink escapes) and may forward
  environment variables named in a manifest's optional `env_passthrough` list (names only). `ai-engine` receives its provider keys this way; no other engine does.
- Common error codes added by the engines: `file_not_found`, `path_outside_workdir`, `invalid_params`, `invalid_pdf`, `pdf_encrypted`, `file_too_large`, `too_many_pages`,
  `invalid_image`, `unsupported_image_format`, `image_too_large`, `language_data_missing`, `ocr_init_failed`, `ai_provider_failed`, `invalid_ai_response`, `unknown_provider`, `model_not_available`, `input_too_large`.
  Deterministic input problems are `retryable:false`; crashes, timeouts and provider outages are retryable.

## Build and test
| Part | Needs | Commands (from the engine folder) |
|---|---|---|
| Go orchestrator | Go >= 1.22 | `go vet ./... && go test ./tests/` ; `go build -o bin/orchestrator ./cmd/orchestrator` (needs `go mod tidy` once to create `go.sum`) |
| Python engines | Python 3.12, `pip install -r requirements.txt pytest jsonschema` | `cd tests && python -m pytest` |
| C++ engines | C++17, CMake >= 3.16, OpenCV dev (image) / libtesseract-dev + libleptonica-dev (OCR) | `cmake -S . -B build && cmake --build build && (cd build && ctest --output-on-failure)` |
| Contracts + all engines + API parity | Python, `backend/requirements-dev.txt` | `cd shared/conformance && HQM_ORCHESTRATOR_BIN=/path/to/orchestrator python -m pytest` |
| Frontend | Node 22 | `npm ci && npm run typecheck && npm test && npm run build` |
Test fixtures (Bengali, English, maths, scanned/garbled PDFs, diagram, skewed and rotated images) are generated by `shared/fixtures/make_fixtures.py` and committed.

## Phase 2 implementation boundaries
- An engine may implement only operations already named in its `planned_operations`; adding a new operation means updating its manifest, tests, and this file in the same change.
- No engine may talk to MongoDB, the network (except `ai-engine` to LLM providers), or another engine. Data in and out is `input`/`output_refs`.
- The orchestrator never contains PDF/OCR/image/AI logic; engines never contain scheduling/retry logic.
- Changing a contract = new `protocol_version`, never a silent change.


## Phase 3 additions
- **`mcq-engine` (Python, standard library only)** - `validate_mcqs`: takes AI output (`params.questions` or an inline JSON reference), returns standardised MCQs
  (`shared/contracts/mcq-question.schema.json`): exactly four options A-D with copied labels removed, answer mapped to A-D (never guessed: a text/number answer
  that could mean two options is left empty and flagged), NFC + whitespace only (maths symbols, Bengali and English untouched), `requires_image` /
  `image_requirement_note` ("Image Required"), source file/page, duplicate detection (`content_key`), and an issue list (`error | warning | info`) with a
  status `valid | needs_review | invalid`. It never calls AI and never touches MongoDB; the Go orchestrator stores the result. A teacher's explicit approval
  (`teacher_reviewed`) settles warnings but never errors or a missing answer.
- **`ai-engine` 0.3.0** - new `extract_mcqs`: built-in rules (no teacher prompt needed; the optional instruction text only adjusts that job and cannot switch rules off),
  chunking of the extracted text, `requires_image` detection (the AI never draws or invents a figure), answers flagged as not verified. It receives **only text and
  permitted metadata** (page ids, OCR confidence, review reasons, figure ids) - never image bytes, image paths or the original files; this is tested.
  Multi-key pool (`<PROVIDER>_API_KEY_1..10`), rotation on 429/quota/rejected key only, state kept between runs in a small file, provider fallback, free offline
  `local` extractor. See `ai-engine/src/ai_engine/keypool.py` and `router.py`.
- **`pdf-extraction`** is now also asked (by the orchestrator) for the embedded images of text-layer pages so a question that depends on a diagram can be flagged.

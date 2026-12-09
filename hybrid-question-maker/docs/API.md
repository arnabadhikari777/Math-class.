# API (v1) - served by the Go orchestrator

The Go orchestrator (`orchestrator serve`) implements the whole `/api/v1` contract. The Phase 1 Flask backend is still in the repo
as the compatibility reference: `shared/conformance/test_api_parity.py` runs both side by side and the three Phase 1 endpoints
answer identically (status, envelope, error codes, headers). Flask is **not** removed.

- Base path `/api/v1`. Every response has `X-API-Version: v1` and `X-Request-ID` (a valid client-sent id is echoed, an unsafe one is replaced).
- Success `{"ok": true, "data": ...}`; failure `{"ok": false, "error": {"code","message","request_id"}, "data"?}` (`shared/contracts/envelope.schema.json`).
  Unknown paths -> 404 `not_found`, wrong method -> 405 `method_not_allowed` (+ `Allow`).
- Additive changes stay in `v1` (new endpoints and optional job fields below were added without changing any Phase 1 field).
- CORS: only origins in `HYBRID_ALLOWED_ORIGINS` (never `*` in production); preflight `OPTIONS` answers 204.
- **Authentication**: `Authorization: Bearer <key>` or `X-API-Key: <key>` with keys from `HYBRID_API_KEYS` (`name:role:key`).
  Roles: `user` (own jobs only) and `admin` (all jobs). Other people's jobs look exactly like missing ones (404). Health endpoints are public;
  `/internal/ping` uses `X-Internal-Secret`. Wrong/missing credentials -> 401 `unauthorized`.
- Limits: JSON body 1 MiB; uploads `HYBRID_MAX_UPLOAD_MB` per file / `HYBRID_MAX_TOTAL_UPLOAD_MB` / `HYBRID_MAX_FILES`; `HYBRID_RATE_LIMIT_PER_MIN` job creations per key (429 + `Retry-After`).

## Endpoints
| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/health` | none | liveness (`status, service, api_version, version, time`; Go adds `implementation:"go"`) |
| GET | `/health/ready` | none | readiness: database ping, database init, and a `ping` of every engine (cached 30 s); 503 `dependency_unavailable` when degraded |
| GET | `/internal/ping` | `X-Internal-Secret` | service-to-service check |
| GET | `/engines[?check=true]` | key | discovered engines: version, language, operations, status (`ok/down/unknown`), latency. Never exposes commands, paths or env. Also lists the pipelines |
| POST | `/jobs` | key | create a job (three forms below) -> 202 + `Location` + job record |
| GET | `/jobs[?limit=1..100]` | key | your jobs, newest first |
| GET | `/jobs/{job_id}` | key | status, `progress{percent,stage,steps[]}`, `error`, `warnings`, `output_refs[]` (with download `url`), `result_available` |
| GET | `/jobs/{job_id}/result` | key | structured content (pipelines) or engine data (single-operation jobs); 409 `not_ready` until finished |
| GET | `/jobs/{job_id}/files/{ref_id}` | key | download a registered output (page image, crop, OCR json). Only files the job registered can be fetched |
| POST | `/jobs/{job_id}/cancel` | key | cancel a queued/running job (202); finished jobs are returned unchanged (200) |
| POST | `/jobs/{job_id}/retry` | key | re-run a failed/cancelled pipeline job from its stored upload as a NEW job (`retry_of`) |

Job statuses: `queued -> running -> (retrying) -> succeeded | failed | cancelled`. Job record schema: `shared/contracts/job.schema.json`.

### Creating jobs
1. **Files -> pipeline** (`multipart/form-data`): repeat field `files` (PDF, PNG, JPEG, TIFF, BMP, WebP - detected by content, not by name),
   optional field `options` (JSON). Options (unknown keys are rejected):
   `pipeline` = `auto` (default) | `normal_pdf` (A) | `scanned_pdf` (B) | `image` (C); `pages` `[1,3,4]`; `languages` `ben+eng`; `dpi` 72-400 (default 250);
   `math` bool; `auto_orient` bool; `min_confidence` 0-100 (default 70); `ai` `{operation, params}` to continue with pipeline D.
2. **Single engine operation** (`application/json`): `{"engine","operation","input":{"refs","params"},"timeout_ms"?}`. Refs may be `inline` data, or `file` refs to
   `jobs/<id>/...` of a job you own. `params.output_dir` is always forced into the new job's own folder. Result: `job.result` (or `/result`).
3. **Pipeline D on text or earlier content** (`application/json`): `{"pipeline":"ai","options":{"text":"..." | "content_job_id":"...","pages":[..],"ai":{"operation","params"}}}`.

AI operations: `understand_question`, `generate_questions` (`params.count/language/difficulty/question_type`), `reason_math`, `verify_answer` (`params.answer` required).
`understand_question` always runs first; the configured operation follows; results are validated before they are accepted (`ai.validated`).
`provider`, `model`, `fallback`, `temperature` may be passed in `ai.params`.

### Pipelines (the orchestrator decides the order; engines never call each other)
| | Flow |
|---|---|
| A `normal_pdf` | PDF upload -> `pdf-extraction.extract_text` -> structured content (no OCR; scanned/garbled pages are flagged `needs_review`) |
| B `scanned_pdf` | upload -> `extract_text` (page facts) -> `extract_pages` -> `preprocess_image` -> `recognize_text` (-> `recognize_math`, `crop_regions` for figures) for every selected page |
| C `image` | upload -> `preprocess_image` -> `recognize_text` (-> math, figure crops) |
| `auto` | A first; pages classified as scanned (`image_only`, `vector_graphics_only`, garbled text layer ...) continue through B's steps; images use C |
| D `ai` | structured content / text -> `understand_question` -> configured operation -> validated result |

Page failures do not lose other pages: failed pages carry `error`, the job succeeds with `result.partial=true` and warnings. A job fails when nothing could be extracted
or when the AI step fails (the extracted content is still saved and readable via `/result`).

Structured content: `shared/contracts/structured-content.schema.json`. OCR text pages carry `confidence` (0-100), `lines[]` with word confidences and `uncertain` flags,
`needs_review` + `review_reasons`. Maths is **never** reported as verified (`latex` is always null, every expression `needs_review`).

### Error codes (selection)
`unauthorized` 401 | `forbidden` 403 (file ref not yours) | `not_found` 404 | `not_ready` 409 | `not_retryable` 409 | `gone` 410 | `payload_too_large` 413 |
`unsupported_media_type` 415 | `unsupported_file_type` 415 | `too_many_requests` 429 | `invalid_options` / `invalid_request` / `no_files` / `empty_file` / `too_many_files` / `unknown_engine` /
`unsupported_operation` 400 | `dependency_unavailable` 503. Job `error.code` values come from the failing engine (`invalid_pdf`, `pdf_encrypted`, `language_data_missing`,
`ai_provider_failed`, `invalid_ai_result`, `engine_timeout`, `job_timeout`, `interrupted` ...).


## Phase 3: sign-in and question bank (all under `/api/v1`, JSON envelope `{ok,data}` / `{ok:false,error}`)
Credentials: a **session token** from Math Class single sign-on (`Authorization: Bearer <session>`) or an optional machine API key. There are no roles: every caller sees only its own data.

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/sso/exchange` `{token}` | trade the 60-second single-use launch token for a session (401 `invalid_token` for expired/replayed/forged) |
| POST | `/auth/session/refresh` | new session token (limited by `HYBRID_SESSION_MAX_HOURS`) |
| GET | `/auth/me` | who is signed in |
| POST | `/jobs` (multipart) with `options.mcq = {instructions?, subject?, set_name?}` | the automatic workflow: extract -> AI -> `mcq-engine` -> save; result in `job.result.mcq` (`set_id`, `counts`) |
| GET | `/question-sets`, `/question-sets/{id}` | sets with counts and processing history |
| PATCH / DELETE | `/question-sets/{id}` | rename / delete a set and its questions |
| GET | `/questions?set_id&status&requires_image&has_image&saved&q&subject&topic&difficulty&language&limit&skip` | browse and search |
| POST | `/questions` | add a question by hand (validated by `mcq-engine`) |
| GET / PATCH / DELETE | `/questions/{id}` | PATCH = teacher edit (re-validated; `version` gives optimistic locking; `teacher_reviewed:true` approves) |
| POST | `/questions/bulk-delete` `{ids}` | delete up to 200 |
| PUT / DELETE | `/questions/{id}/image` | attach / detach an image chosen from the Math Class Image Library (`image_id`, https `url`) |
| POST | `/questions/export` `{ids}` | the questions Math Class may import; the others come back under `blocked` with the reason |


## Phase 4 changes (additive; nothing was removed)
**Question object** (`/questions`, `/questions/{id}`, `/question-sets/...`) gained these fields. Old stored questions simply lack them (empty / null); every field is optional for clients.

| Field | Meaning |
|---|---|
| `origin` | `extracted` \| `converted` \| `generated` \| `manual`. Taken from the MCQ engine; **never** overwritten by a generic value (before: every extracted question was stored as `generated`). |
| `source_answer`, `source_answer_found` | the answer exactly as the source document prints it (inline or from its answer key) |
| `answer_source` | `source_inline` \| `source_key` \| `ai` \| `teacher` \| `none` \| `unknown` (legacy) |
| `answer_match_status` | `matched` \| `not_matched` \| `mismatch` \| `none` |
| `answer_verified`, `verification_method`, `verification_confidence`, `verification_issues[]` | **independent** verification only (`sympy_equation`, `sympy_arithmetic`, `llm_independent_solve`, `none`). A source answer alone is not "verified". |
| `answer_status` | the one status for display: `independently_verified` \| `source_matched` \| `source_not_matched` \| `answer_mismatch` \| `verification_uncertain` \| `no_source_answer` \| `teacher_confirmed` \| `answer_set` |
| `ai_provider`, `ai_model`, `ai_level` | which provider really produced the question; `ai_level` is `llm` or `basic` (rule-based reading, never presented as AI) |
| `original_text`, `source_solution`, `extraction_method`, `ocr_confidence`, `source_number`, `chunk_index` | provenance |
| `metadata_source` | `ai` \| `teacher` \| `teacher_hint` \| `unknown`: a teacher-edited subject/topic/difficulty is recorded as `teacher` and is never replaced by AI values |
| `also_found_in[]` | `{file_name, page_number, job_id}`: where the same question was found again (the duplicate itself is not stored twice) |
| `processing_status`, `importable`, `import_blocker` | derived by the server: `ready` \| `needs_review` \| `invalid` \| `waiting_for_image`. A missing image or answer is never `ready`. |

PATCH rules: choosing `correct_option` sets `answer_source: "teacher"` and clears the earlier verification; editing subject/topic/difficulty sets `metadata_source: "teacher"`. Fields the client does not send are not changed.

**Question set**: `status` is `complete` \| `partial` \| `failed`; `chunks[]` = `{index, status (done|done_basic|failed|pending), page_numbers, files, signature, reason}`; `counts` gained `ready` and `failed`.

**Job result** `result.mcq` gained `chunks_total`, `chunks_done`, `pending_pages`, `notices[]` (machine codes: `basic_reading_used`, `fallback_used`, `partial_processing`, `options_detected_incorrectly`, `questions_without_options_skipped`, `answer_key_conflicts`), `api_calls`, `usage` (`input_tokens`/`output_tokens`/`thinking_tokens`/`total_tokens`, each `null` when the provider reported none, plus `available`), `estimated_input_tokens` (an estimate, not provider data), `ai` (provider, model, kind, timing, fallback, safe diagnostics: finish reason, HTTP status ...), `failed_chunks[]`, `origins`, `resumed`.

**Partial processing**: a job whose document was processed only in part ends `failed` with error `partial_processing` (`retryable: true`, details `set_id`, `done`, `total`, `pending_pages`). The questions found so far ARE saved. `POST /jobs/{id}/retry` then continues in the **same** set and sends only the parts that are not done (no duplicates). Retries of a job that had `options.mcq = {}` now keep the question stage (before, the empty object was dropped and the retried job produced no questions).

**AI engine** (`engines/python/ai-engine`): `list_models` additionally returns `chain`, `active_provider`, `active_is_full_ai` and, with `check_live`, `live.default_model` (exists / supports generateContent). New provider error codes: `provider_empty_response`, `provider_output_truncated`, `provider_blocked_prompt|safety|recitation|other`, `provider_unsupported_config`, `provider_capability_limited`, `local_invalid_result`, `local_failed`, `provider_invalid_json`. Diagnostics never contain keys, headers or document text.

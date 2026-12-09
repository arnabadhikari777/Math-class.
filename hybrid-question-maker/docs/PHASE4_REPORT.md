# Phase 4 report — AI engine, question processing, answer verification, UI, deployment

Scope: the ZIP delivered as `Math-class_-main.zip` (the file name in the brief, `Hybrid-Question-Maker-Phase3-Fixed.zip`, was not the uploaded name; the project inside matches the described layout).
Honesty rule used throughout: **a statement below is marked "tested" only if an automated test ran it in this environment.**

## 1. Root causes found (by reading the code, then proven by tests where possible)

| # | Symptom | Root cause (file / function) | Fix | Proof |
|---|---|---|---|---|
| 1 | Gemini receives ~7,000 input tokens and produces **0 output tokens** | **Not reproducible here: there is no live API key and the sandbox cannot reach Google.** Code-level causes that each produce exactly this symptom: (a) `generationConfig.maxOutputTokens` is ONE budget for *thinking + answer* on Gemini 3.x ("thinking" models); the adapter sent no `thinkingConfig`, so the model could spend the whole budget and return `finishReason: MAX_TOKENS` with no text; (b) the adapter sent no `responseMimeType`/`responseJsonSchema`; (c) `GeminiProvider.complete` turned *every* empty candidate into the same generic `provider_bad_response`, so the real reason (MAX_TOKENS, SAFETY, blocked prompt ...) was thrown away; (d) `deployment/render.yaml` — the blueprint `docs/DEPLOYMENT.md` points to — set **`AI_PROVIDER=local`**, so with that file Gemini was never called at all. | `providers/gemini.py` rewritten: `thinkingLevel: minimal` (Gemini 3.x), structured JSON output, one explicit error per case, full diagnostics, usage "unavailable" instead of 0, plain retry when Gemini rejects an optional setting; `render.yaml` / `.env.example` select Gemini and the model explicitly | `tests/test_gemini.py` (30 tests, real HTTP server speaking Gemini's wire format). **Live Gemini call: not tested.** |
| 2 | Local result "$.options: too many items (internal_error)" | `LocalProvider._understand` collected **every** option-looking line of the whole chunk (all questions), then schema allowed ≤10. In addition `Router.run_json` raised `EngineError` for a native-provider schema failure, but fallback handling only catches `ProviderError` → no fallback, reported as `internal_error`. | `_first_question_options` (first question only, max 4, extras reported); `Router._run_native` converts every native failure to `ProviderError`; chain is finite, each provider visited once (no loop) | `test_mcq_contract.py::test_local_understand_reads_only_the_first_questions_options`, `test_gemini.py::test_native_validation_failure_now_falls_back...` |
| 3 | Next question's options merged into the current one | `mcqparse.parse_mcqs`: a numbered line without options was appended to the previous question's text | numbered line with number = previous+1 closes the current question; option-less questions are reported (`capability_limits`), never converted by guessing; a 5th/6th option is kept as an extra, not glued to D | `test_mcq_contract.py` (parsing tests) |
| 4 | Retried job produced **no questions** | `service.NormalizeStoredOptions` dropped an *empty* `mcq` object — which is exactly what every automatic upload sends — so the retried job skipped the question stage | keep the empty `mcq` object | `TestPhase4_PartialProcessing...`, `TestPhase4_NormalizeStoredOptionsKeepsTheEmptyMcqSwitch` |
| 5 | Pages silently lost | (a) `_chunk_pages` cut every line longer than the chunk size (`line[:limit]`); (b) the loop `break`s after the first failed chunk and the rest was reported only as a free-text warning; (c) job reported *Succeeded* with partial data | no text is dropped; per-chunk records (index, pages, files, signature, done/failed/pending + reason); provider-wide failure stops the run (quota protected) and leaves the rest `pending`; job ends `failed/partial_processing`; Retry resumes only missing chunks in the same set | `test_extract.py` (3 tests), Go `TestPhase4_Partial...` (real engines) |
| 6 | Extracted questions stored as `generated` | `service.FromValidated(..., "generated", ...)` hard-coded | origin comes from the engine (`extracted/converted/generated`), `manual` for teacher entries, default `extracted`, unknown values rejected | `TestPhase4_OriginAnswerRecord...`, `TestPhase4_FromValidatedKeepsTheEngineOrigin...` |
| 7 | "Answer not verified" on every extracted question | `tasks.extract_mcqs` set `answer_verified=False` unconditionally and the UI keyed the badge on `origin=="generated"` — source answer and independent verification were one flag | separate fields + derived `answer_status`; SymPy/arithmetic check; key join; no blanket badge | `test_answer_model.py` (15), `test_mcq_contract.py`, Go e2e |

## 2. What changed (file by file)

| File | Existing problem | Change | Test result |
|---|---|---|---|
| `engines/python/ai-engine/src/ai_engine/providers/gemini.py` | see 1 | rewritten (structured output, finish reasons, usage, plain retry, `live_model_info`) | `test_gemini.py` pass |
| `.../providers/base.py` | one generic mapping for HTTP 400; usage coerced; no diagnostics | `scrub()`, `ProviderError.diagnostics`, `Completion.diagnostics`, `normalize_usage()` (absent ≠ 0), HTTP-status capture, `provider_unsupported_config` vs `provider_misconfigured`, provider error detail (credential-scrubbed) | pass |
| `.../providers/anthropic.py`, `openai_compat.py` | — | accept the new optional `schema` argument | pass |
| `.../providers/local.py` | `_understand` bug (2); no capability limits | first-question options, `CapabilityLimited`, honest limit notes in docstring | pass |
| `.../mcqparse.py` | merge bug (3); no answer keys | rewritten: Roman numerals stay statements, Bengali labels, extras kept, `parse_answer_key` | pass |
| `.../router.py` | native failure bypassed fallback (2); no call counting; no fallback record | `_run_native`, failure records, `original_provider`/`fallback_reason`, `api_calls`, normalized + summed usage, safe diagnostics, `wire_schema` | pass |
| `.../validation.py` | contradictory option limits (10 vs 4 vs "exactly 4") | single `MCQ_OPTION_COUNT = 4`; strict wire schema (what a provider must produce) vs tolerant answer schema (keeps and reports a 3- or 5-option question instead of failing the chunk and paying a repair call); `item_contract_problems`; `SOLVE_SCHEMA` | pass |
| `.../tasks.py` | see 5; blanket unverified; no provenance | `extract_mcqs`/`_run_chunk` rewritten (chunk records, resume via `chunk_indices`, halve-on-truncation once, per-page figure association, OCR-suspicion flags, provenance, answer step, optional LLM cross-check, notices, call/usage accounting); `list_models` shows `active_provider` | pass |
| `.../answers.py` (new) | — | source-answer mapping (letter / Bengali label / text / number), answer-key join, SymPy equation + arithmetic verification (conservative), mismatch handling | pass |
| `.../config.py`, `engine.json` | no Gemini switches | `AI_GEMINI_THINKING_LEVEL`, `AI_GEMINI_STRUCTURED`, `AI_VERIFY_LLM`, `AI_VERIFY_MAX_CALLS`, `AI_CHUNK_MIN_CHARS`; manifest == `PASSTHROUGH_ENV` (tested) | pass |
| `engines/python/mcq-engine/src/mcq_engine/validate.py`, `normalize.py` | one boolean; no origin; no duplicate review | answer record, `answer_status`, origin, never-waived `answer_mismatch`/`source_answer_not_matched`, `basic_reading`/`suspicious_ocr` warnings, `text_key`/`option_set_key`, reordered-option and near-duplicate marking (nothing deleted) | 36 pass |
| `engines/go/.../questions/types.go`, `memory.go`, `mongo.go` | no answer record; no `Seen`; no chunks | new fields, `ProcessingStatus()` (derived), `MarshalJSON` adds `processing_status/importable/import_blocker`, `Recount`, `AddSeen`, `SetChunks` | memory store tested; **Mongo implementations compile-checked only** |
| `.../service/mcq.go` | origin `generated`; no resume; partial = success | `mcqStage` rewritten (resume in same set, `partial_processing`, `Seen` on duplicates, summary with notices/usage/diagnostics) | Go e2e pass |
| `.../service/options.go` | dropped empty `mcq` (4) | keep it | pass |
| `.../api/teacher.go` | edits lost the answer record | `rawOf` carries it; teacher answer → `answer_source=teacher`; teacher metadata → `metadata_source=teacher` | pass |
| `frontend/src/ui/processing.ts` (new), `app.ts`, `ui/review.ts`, `api/types.ts`, `styles.css` | technical wall of text; 9 buttons per card; metadata form | teacher summary (found/ready/review/image/failed + ONE next action), plain-language notices, collapsed *Technical details*; card = question, 4 options, ✓, status, source + **Edit** + one **More** menu; bulk bar only after selection; search + one filter; compact "Detected: …" metadata, sent only when changed; one primary **Save** | 49 pass (incl. live e2e) |
| `templates/teacher/hybrid/bank.html`, `static/js/hybrid_bank.js`, `static/css/hybrid_bank.css` | same on the Math Class side | same simplification; image filter merged into the status filter; "Set options" menu; no *Save & approve* button (checkbox instead) | `tests/test_hybrid.py` 14 pass |
| `render.yaml`, `deployment/render.yaml`, `.env.example` | `AI_PROVIDER=local` in the deployment blueprint; model not explicit | Gemini explicit + model + new variables | YAML parses |
| `shared/contracts/mcq-question.schema.json` | — | optional new properties | conformance pass |
| `docs/API.md`, `HYBRID_PHASE4_DEPLOYMENT_BN.md`, this file | — | documentation | — |
| Tests added | | `test_gemini.py`, `test_mcq_contract.py`, `test_answer_model.py`, `shared/conformance/test_mcq_contract.py`, Go `phase4_test.go`, `phase4_model_test.go`, frontend `phase4_ui.test.ts`, `processing_page.test.ts`, `tests/test_hybrid.py::test_06b`; updated: `test_extract.py`, `review.test.ts`, `e2e.test.ts` (stale engine list) | |

New files: `answers.py`, `processing.ts`, the test files above, `HYBRID_PHASE4_DEPLOYMENT_BN.md`, `docs/PHASE4_REPORT.md`. Removed files: none.

## 3. Contracts, fields, variables
* **API (additive)**: see `docs/API.md` "Phase 4 changes". New job error `partial_processing`; question-set `status: failed`; question and `result.mcq` fields.
* **Database (MongoDB)**: question documents gain the optional fields listed in the API section plus `text_key`, `option_set_key`; set documents gain `chunks`; counts gain `ready`, `failed`. No field was removed or renamed; old documents read as before. No new index.
* **New environment variables**: `AI_GEMINI_THINKING_LEVEL`, `AI_GEMINI_STRUCTURED`, `AI_VERIFY_LLM`, `AI_VERIFY_MAX_CALLS`, `AI_CHUNK_MIN_CHARS` (all forwarded to the AI engine; defaults are safe). **Changed defaults in the blueprints**: `AI_PROVIDER` `local` → `gemini`; `AI_GEMINI_DEFAULT_MODEL=gemini-3.5-flash-lite`; `AI_MAX_OUTPUT_TOKENS=8192`.
* **Deprecated/removed**: none. **New dependencies**: none (SymPy was already required by the AI engine).

## 4. Gemini model verification
Google's documentation lists **`gemini-3.5-flash-lite`** (GA 21 Jul 2026; supports `generateContent`, structured JSON output, a `thinkingLevel` control; for this model Google says custom temperature/topK/topP are not honoured, so the adapter does not send them). The Gemini Developer API forum thread I found shows the same ID on `v1beta`. **Not verified:** that the model is enabled on *your* free-tier project and its quota; the live `models` endpoint could not be called from here. The guide (§3, §4) and `list_models check_live` let you verify exactly this in one step. The model is never replaced silently.

## 5. Test report (this environment, final run)
| Suite | Result |
|---|---|
| AI engine (pytest) | 112 pass (51 before this phase) |
| MCQ engine (pytest) | 36 pass |
| PDF extraction (pytest) | 13 pass (unchanged) |
| Shared conformance (pytest, with the built orchestrator binary) | 33 pass |
| Legacy Flask backend (pytest, `mongomock` installed) | 37 pass (unchanged) |
| Go orchestrator (`go vet`, `go test ./...`, real Python + C++ engines built here) | 74 pass, 6 skipped (the MongoDB tests: no `mongod` here) |
| C++ engines (ctest) | 2/2 and 2/2 pass |
| Frontend (vitest, typecheck, production build) | 49 pass including the 6 live end-to-end tests against the running Go API |
| Math Class (pytest, whole repo) | 371 pass, 1 fail: `test_exam_stage56::test_old_unused_add_questions_template_is_gone` — **fails identically on the untouched original ZIP**, unrelated to this work |

Workflow covered by automated tests: PDF upload → text extraction → AI step (fake OpenAI-compatible server and local reader) → MCQ validation → answer-key match → SymPy verification → saving → review/edit API → export. Not automated: the final hop *Math Class bank page → import into an exam in a real browser* (the import endpoints are covered by the existing Math Class tests, which pass).

## 6. Not done / limitations (please read)
1. **No live Gemini request was made** (no key; no network route). Everything about Gemini is tested against a local server that speaks Gemini's wire format. The request shape follows Google's documentation, and the adapter retries once without optional settings if Gemini rejects them, but a real call is the one test only you can run (guide §4–5).
2. **Vision (Part 11E) is not implemented.** The AI engine still receives text only. Figures are associated per page (a figure id from another page is dropped and flagged), questions that need a figure are flagged `needs_image_review` / "Waiting for image", and nothing about a diagram is invented.
3. **C++ OCR / image engines were not changed** (rotation, skew, low resolution, Bengali recognition). Phase 3 tests for them still pass. New in Python: OCR-risk flags (`90°` read as `900`, `x` read as `%`, unreadable operator) that raise a warning and never rewrite text; every question from an OCR page waits for the teacher.
4. **Duplicates**: exact repeats (same question + same options) across jobs/PDFs are skipped and the new source is kept on the existing question. Reordered options and near-identical wording are detected **within one job** and shown as "possible duplicate"; across jobs the keys (`text_key`, `option_set_key`) are stored but not yet compared.
5. **MongoDB**: `AddSeen` and `SetChunks` for MongoDB are compile-checked and follow the existing patterns, but no MongoDB server was available, so they are untested against a real database. Render and Atlas were not exercised; the Docker image was not built.
6. **Browser rendering**: UI behaviour is tested in jsdom and by static checks of the Math Class page; responsiveness comes from CSS rules and was not checked on a real phone/browser.
7. The answer-key join needs the question's printed number (`source_number`) and a recognisable key section; numbers that appear twice are deliberately not matched. SymPy verification is deliberately narrow (plain "solve this equation" / "evaluate this arithmetic" questions with numeric options): anything else is reported as `verification_not_possible`, never guessed. `AI_VERIFY_LLM=1` adds an independent model solve (not shown the proposed answer); a model agreeing with its own earlier answer is never "verified".
8. Subject/topic labels are requested in English so filters group consistently; question text is never translated. Teachers can override.
9. The brief's per-question classification (existing MCQ / no options / with answer / with solution / needs diagram / unreadable) is represented by `origin`, `answer_source`, `source_solution`, `requires_image` and flags, not by one extra enum.
10. After the Math Class files are updated, old servers still work (all new fields are optional); old questions show no answer badge until reprocessed.

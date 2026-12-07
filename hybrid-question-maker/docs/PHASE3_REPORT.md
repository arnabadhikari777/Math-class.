# Phase 3 report - audit, engine upgrade, automatic MCQ generation, Math Class integration

Date of work: 2026-12-06. Everything below was checked by running it in this environment unless it says **NOT TESTED**.

## 1. Audit findings (Phase A) and what changed because of them
| Finding | Consequence |
|---|---|
| PythonAnywhere **Free** cannot open MongoDB connections (only HTTP(S) to an allow-list; checked on PythonAnywhere's help page) | Math Class does **not** connect to MongoDB. The teacher's browser calls the Hybrid API (signed-in via Math Class); Math Class only imports the selected questions into its own SQLite tables. Collections `mc_*` are therefore not used. |
| Go auth was static API keys with an `admin` role; no sessions/SSO | Roles removed (no admin); Math Class single sign-on added; keys are optional machine credentials. |
| AI engine: one key per provider; "generate" invented *new* questions with changed numbers; no `requires_image`; 2048 output tokens; default model `gemini-2.0-flash` (retired 2026-06-01) | key pool, `extract_mcqs` with built-in rules, chunking, `requires_image`, 4096 tokens, new default `gemini-flash-lite-latest` (**not verified against the real API**). |
| No MCQ engine; no question storage; text-layer PDF pages never listed their pictures | `mcq-engine`, `hqm_question_sets`/`hqm_questions`, `extract_images` for text pages. |
| Tesseract cannot read maths; measured Bengali sample: text good, but `90°` came out as `900`, `x` as `%`, one option lost | every question read by OCR waits for the teacher's approval (flag `ocr_source`); maths is never reported as verified. |
| Existing test `test_old_unused_add_questions_template_is_gone` was failing before any change | the dead template was deleted; the test passes. |
| Cloudflare `_headers`, `pages.dev` examples, `render.yaml` in a sub-folder | replaced by the root `render.yaml` (Docker backend + Static Site) with headers/CSP in it. |

## 2. What was built
- **mcq-engine** (Python, stdlib only): validation, normalisation (NFC + whitespace only), answer mapping that never guesses, duplicate detection, issues + status, image flag, source references, teacher-approval semantics. Schema: `shared/contracts/mcq-question.schema.json`.
- **AI engine 0.3.0**: `extract_mcqs`; key pool (`*_API_KEY_1..10`) with rotation only on 429/quota/rejected key (also detects Gemini-style "API key not valid" and Anthropic-style "credit balance" arriving as HTTP 400), persisted cool-downs, no rotation for bad input/outages/404 model errors, provider fallback, free offline `local` extractor, no secrets in logs/errors. AI receives text + permitted metadata only (tested).
- **Go orchestrator**: automatic stage (`options.mcq`) extract -> AI -> mcq-engine -> save; question/set APIs with optimistic locking, per-owner isolation, duplicate protection (unique index on owner+content key), image attach (from the Math Class Image Library), export gate (only importable questions leave); SSO exchange with signature/issuer/audience/lifetime/single-use checks; MongoDB stores + indexes.
- **Frontend (Render Static Site)**: sign-in gate (token removed from the address bar first), upload with optional instructions, progress, review (edit, add, delete, select, approve, save for later, bulk approve, "Image Required"), links into Math Class.
- **Math Class**: dashboard buttons, `/teacher/hybrid/launch`, **Hybrid Question Bank** page (browse, search, filters, detail, edit, delete, image attach/upload through the existing image service, selection, history, add to a *draft* test through the existing `import_into_test`), CSP opened for exactly one extra origin.
- **Deployment**: root `render.yaml`, both `.env.example`, `DEPLOYMENT_GUIDE_BN.md`, docs.

## 3. Deliberate deviations from the brief (and why)
1. **No direct Math Class -> MongoDB** (PythonAnywhere Free limitation; the user agreed: "no need to connect"). 
2. **Session = short-lived signed bearer token, not a cookie**: frontend and backend are different `onrender.com` sites (cross-site) and the brief itself asks not to depend on third-party cookies.
3. **Removed the Admin role** from the Go backend (brief: single teacher). `HYBRID_API_KEYS` is now `name:key`; the old `name:role:key` form still parses and the role is ignored.
4. A question that came from OCR is never "ready" until the teacher approves it (measured OCR errors above).
5. The existing naming test now allows the new section name "Hybrid Question Bank" (it still bans the old names).

## 4. Tests actually run (this environment, 2026-12-06)
| Suite | Result |
|---|---|
| Go: `go vet`, `internal/auth`, `internal/questions`, `tests` (real Python + C++ engines, real Tesseract `ben`+`eng`) | pass (the `tests` package ~48 s) |
| C++ image-processing / ocr-engine (CMake + ctest) | 2/2 and 2/2 pass |
| `pdf-extraction` 13, `ai-engine` 49, `mcq-engine` 21 pytest | pass |
| Flask legacy `backend` 37 pytest | pass |
| Conformance (with the built orchestrator binary) 30 | pass |
| Frontend: `tsc --noEmit`, vitest 29 pass + 6 skipped (need a running API), `vite build` | pass |
| Math Class full suite | **371 pass**, 0 fail |

End-to-end coverage with real engines (Go `tests/teacher_test.go`): SSO exchange (good / expired / wrong audience / wrong issuer / too long-lived / replayed / concurrent replay / forged), PDF text -> questions saved, image (PNG rendered with text) -> real OCR -> question saved, "Image Required", export gate, edit + approve, optimistic lock, image attach (unsafe URLs refused), duplicate skip on re-upload, per-teacher isolation, manual add, filters, delete/bulk delete/set delete.
Math Class (`tests/test_hybrid.py`): access control, CSRF, launch token claims and signature, token not in query string, CSP, bank page (only draft tests), image list/upload via the existing service (Cloudinary mocked), import into the existing tables, duplicate protection in two places, Draft/Publish rule, image rules, input validation.

### NOT TESTED
Real Render deploy and Docker build; real MongoDB Atlas (the Mongo stores compile and mirror the tested in-memory stores, but never ran against a server, nor did the unique/TTL indexes); any real AI provider (the mocked provider server is what was exercised, including the default Gemini model name); real PythonAnywhere; the Hybrid frontend and the Math Class bank-page JavaScript in a real browser (jsdom unit tests and `node --check` only); the full "launch from Math Class -> Hybrid -> back" flow across two real servers; PDF scans with mixed layouts and geometry/graph pages (diagram detection is the pre-existing heuristic and was not re-evaluated); Bengali handwriting; memory use of OCR on the Render Free 512 MB plan.

## 5. Bugs fixed
- Numeric answers ("4") that could mean option number 4 *or* the option whose text is 4 were mapped silently; now left empty and flagged (found by the new tests).
- Retired default Gemini model; HTTP 404 (model not found) now moves to the next provider instead of ending the job; Gemini/Anthropic bad-key and no-credit answers delivered as HTTP 400 now trigger key rotation.
- Dead template `add_questions.html` removed (pre-existing failing test).
- Text-layer PDF pages did not report their pictures (figure questions could not be flagged).

## 6. Remaining limitations
- Maths OCR (fractions, roots, degrees, sigma...) is not solved by Tesseract; such questions need teacher editing. No additional OCR component was added (nothing free and installable could be evaluated here); the pipeline flags OCR text instead of trusting it.
- Answers written by AI are marked *not verified*; SymPy verification of the AI's answer is not wired into the automatic flow.
- Gemini's free quota is per Google project (use one project per key) and may be used by Google for training; free limits can change.
- Render Free sleeps, has no persistent disk and 512 MB RAM; large or many-page uploads may fail or be slow. Limits were lowered to 15 MB/file, 8 files.
- Importing marks a Hybrid question as copied only by duplicate detection; there is no "already used in test X" badge (no schema change was made to Math Class).
- The session lives in the tab's `sessionStorage`.

## 7. Files
### New
- `backend/routes/teacher/hybrid.py`
- `backend/services/hybrid_sso.py`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/api/teacher.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/auth/mongo.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/auth/token.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/auth/token_test.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/questions/memory.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/questions/memory_test.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/questions/mongo.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/questions/types.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/service/mcq.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/tests/teacher_test.go`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/keypool.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/mcqparse.py`
- `hybrid-question-maker/engines/python/ai-engine/tests/test_extract.py`
- `hybrid-question-maker/engines/python/ai-engine/tests/test_keypool.py`
- `hybrid-question-maker/engines/python/mcq-engine/engine.json`
- `hybrid-question-maker/engines/python/mcq-engine/requirements-dev.txt`
- `hybrid-question-maker/engines/python/mcq-engine/requirements.txt`
- `hybrid-question-maker/engines/python/mcq-engine/src/mcq_engine/__init__.py`
- `hybrid-question-maker/engines/python/mcq-engine/src/mcq_engine/__main__.py`
- `hybrid-question-maker/engines/python/mcq-engine/src/mcq_engine/engine.py`
- `hybrid-question-maker/engines/python/mcq-engine/src/mcq_engine/normalize.py`
- `hybrid-question-maker/engines/python/mcq-engine/src/mcq_engine/protocol.py`
- `hybrid-question-maker/engines/python/mcq-engine/src/mcq_engine/validate.py`
- `hybrid-question-maker/engines/python/mcq-engine/tests/pytest.ini`
- `hybrid-question-maker/engines/python/mcq-engine/tests/test_mcq.py`
- `hybrid-question-maker/frontend/src/auth.ts`
- `hybrid-question-maker/frontend/src/ui/review.ts`
- `hybrid-question-maker/frontend/tests/auth.test.ts`
- `hybrid-question-maker/frontend/tests/review.test.ts`
- `hybrid-question-maker/shared/contracts/examples/mcq-question.valid.json`
- `hybrid-question-maker/shared/contracts/mcq-question.schema.json`
- `render.yaml`
- `static/css/hybrid_bank.css`
- `static/js/hybrid_bank.js`
- `templates/teacher/hybrid/bank.html`
- `tests/test_hybrid.py`
### Changed
- `.env.example`
- `backend/bootstrap.py`
- `backend/config.py`
- `backend/middleware/security.py`
- `hybrid-question-maker/.env.example`
- `hybrid-question-maker/DEPLOYMENT_GUIDE_BN.md`
- `hybrid-question-maker/README.md`
- `hybrid-question-maker/deployment/verify-install.sh`
- `hybrid-question-maker/docs/API.md`
- `hybrid-question-maker/docs/DEPLOYMENT.md`
- `hybrid-question-maker/docs/ENGINES.md`
- `hybrid-question-maker/docs/PHASE2_REPORT.md`
- `hybrid-question-maker/docs/TESTING.md`
- `hybrid-question-maker/engines/go/backend-orchestrator/cmd/orchestrator/serve.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/api/handlers.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/api/server.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/config/config.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/jobs/mongo.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/service/options.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/service/pipeline.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/internal/service/service.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/tests/api_helpers_test.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/tests/api_test.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/tests/config_workspace_test.go`
- `hybrid-question-maker/engines/go/backend-orchestrator/tests/registry_test.go`
- `hybrid-question-maker/engines/python/ai-engine/engine.json`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/config.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/engine.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/providers/anthropic.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/providers/base.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/providers/gemini.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/providers/local.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/providers/openai_compat.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/router.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/tasks.py`
- `hybrid-question-maker/engines/python/ai-engine/src/ai_engine/validation.py`
- `hybrid-question-maker/engines/python/ai-engine/tests/conftest.py`
- `hybrid-question-maker/frontend/README.md`
- `hybrid-question-maker/frontend/package.json`
- `hybrid-question-maker/frontend/src/api/client.ts`
- `hybrid-question-maker/frontend/src/api/types.ts`
- `hybrid-question-maker/frontend/src/app.ts`
- `hybrid-question-maker/frontend/src/main.ts`
- `hybrid-question-maker/frontend/src/styles.css`
- `hybrid-question-maker/frontend/src/vite-env.d.ts`
- `hybrid-question-maker/shared/conformance/test_api_parity.py`
- `hybrid-question-maker/shared/conformance/test_contracts_and_engines.py`
- `templates/teacher/teacher_dashboard.html`
- `tests/test_workspace_v3.py`
### Removed
- `hybrid-question-maker/deployment/render.yaml`
- `hybrid-question-maker/frontend/public/_headers`
- `templates/teacher/add_questions.html`

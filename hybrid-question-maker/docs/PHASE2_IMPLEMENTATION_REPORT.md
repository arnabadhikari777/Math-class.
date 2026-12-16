# Phase 2 – Implementation report

Question generation, verification, academic categories, question sets, tests and Indian Standard Time, implemented on the Phase 1.1 architecture. Nothing from Phase 3 was started. Details: `PHASE2_ARCHITECTURE.md`, `PHASE2_CATEGORY_SYSTEM.md`, `PHASE2_DIFFICULTY_LEVELS.md`, `PHASE2_IST_TIMEZONE.md`, `PHASE2_TEST_SYSTEM.md`, `PHASE2_TEST_RESULTS.md`, `PHASE2_DEPLOYMENT_BN.md` (Bengali).

## 1. What was implemented

| Requirement | Status |
|---|---|
| Teacher workflow by selection only (class, subject, chapter, optional topic, difficulty 1-10, count 1-30); no prompt box, no question-type control (always MCQ); unknown fields such as `prompt` are refused | done |
| Ten class-relative difficulty levels stored centrally; predefined instruction built by Go (never shown to the teacher) | done |
| Python Gemini engine: one question per request, structured JSON (response schema), key slots with automatic fallback on quota/rate limit, rejected-key handling, retries with back-off for 5xx/timeouts, malformed-output handling, strict validation, no key ever returned/logged | done; **live Google service not called** (see limitations) |
| Rust and C++ verification engines: independent implementations of one specification, deterministic methods only, honest `not_checkable` | done |
| Go orchestration: validation, id resolution, job lifecycle, retries, duplicate-request and duplicate-question protection, parallel verification, final status, progress/health endpoints | done |
| Academic categories with stable ids, hierarchy rules, auto classes, duplicate prevention, rename/move/archive/delete-when-safe, counts, import mechanism instead of invented curriculum | done; **no curriculum content shipped** (none exists in the repository) |
| Category-wise question search (all filters together, pagination, empty states, fixed at the data-model level) | done |
| Question records with every requested field; Question Sets; saved sets; teacher review with recorded answer changes; answer key view | done |
| Test mode with hidden answers, navigation, unanswered list, submit, server-side scoring, results only after submission | done |
| IST everywhere teacher-facing, UTC storage, IST day boundaries, tests under different server zones | done (HQM and Math Class) |
| Documentation (8 files incl. Bengali guide) | done |

## 2. Files

Counts: 53 added, 80 modified, 0 removed (build output, `node_modules`, caches excluded).

**Added**
```
hybrid-question-maker/backend/go-orchestrator/internal/api/phase2.go
hybrid-question-maker/backend/go-orchestrator/internal/curriculum/importer.go
hybrid-question-maker/backend/go-orchestrator/internal/curriculum/memory.go
hybrid-question-maker/backend/go-orchestrator/internal/curriculum/mongo.go
hybrid-question-maker/backend/go-orchestrator/internal/curriculum/service.go
hybrid-question-maker/backend/go-orchestrator/internal/curriculum/types.go
hybrid-question-maker/backend/go-orchestrator/internal/difficulty/difficulty.go
hybrid-question-maker/backend/go-orchestrator/internal/genbank/memory.go
hybrid-question-maker/backend/go-orchestrator/internal/genbank/mongo.go
hybrid-question-maker/backend/go-orchestrator/internal/genbank/types.go
hybrid-question-maker/backend/go-orchestrator/internal/generation/service.go
hybrid-question-maker/backend/go-orchestrator/internal/genprompt/prompt.go
hybrid-question-maker/backend/go-orchestrator/internal/qsets/qsets.go
hybrid-question-maker/backend/go-orchestrator/internal/timeutil/ist.go
hybrid-question-maker/backend/go-orchestrator/internal/verification/verification.go
hybrid-question-maker/backend/go-orchestrator/tests/p2_curriculum_test.go
hybrid-question-maker/backend/go-orchestrator/tests/p2_e2e_test.go
hybrid-question-maker/backend/go-orchestrator/tests/p2_generation_test.go
hybrid-question-maker/backend/go-orchestrator/tests/p2_helpers_test.go
hybrid-question-maker/backend/go-orchestrator/tests/p2_qsets_test.go
hybrid-question-maker/backend/go-orchestrator/tests/p2_store_test.go
hybrid-question-maker/backend/go-orchestrator/tests/p2_time_test.go
hybrid-question-maker/docs/PHASE2_ARCHITECTURE.md
hybrid-question-maker/docs/PHASE2_CATEGORY_SYSTEM.md
hybrid-question-maker/docs/PHASE2_DIFFICULTY_LEVELS.md
hybrid-question-maker/docs/PHASE2_IST_TIMEZONE.md
hybrid-question-maker/docs/PHASE2_TEST_RESULTS.md
hybrid-question-maker/docs/PHASE2_TEST_SYSTEM.md
hybrid-question-maker/docs/curriculum-import-template.json
hybrid-question-maker/engines/cpp/answer-verification/include/verify.hpp
hybrid-question-maker/engines/cpp/answer-verification/tests/test_vectors.cpp
hybrid-question-maker/engines/python/gemini-engine/src/gemini_engine/client.py
hybrid-question-maker/engines/python/gemini-engine/src/gemini_engine/generate.py
hybrid-question-maker/engines/python/gemini-engine/src/gemini_engine/keys.py
hybrid-question-maker/engines/python/gemini-engine/tests/test_generate.py
hybrid-question-maker/engines/rust/answer-verification/src/verify.rs
hybrid-question-maker/engines/rust/answer-verification/tests/vectors.rs
hybrid-question-maker/frontend/js/categories.js
hybrid-question-maker/frontend/js/generate.js
hybrid-question-maker/frontend/js/picker.js
hybrid-question-maker/frontend/js/search.js
hybrid-question-maker/frontend/js/sets.js
hybrid-question-maker/frontend/js/time.js
hybrid-question-maker/frontend/tests/phase2.test.mjs
hybrid-question-maker/shared/contracts/schemas/answer-verify-request.schema.json
hybrid-question-maker/shared/contracts/schemas/answer-verify-response.schema.json
hybrid-question-maker/shared/contracts/schemas/question-generate-request.schema.json
hybrid-question-maker/shared/contracts/schemas/question-generate-response.schema.json
hybrid-question-maker/shared/contracts/schemas/verification-check.schema.json
hybrid-question-maker/shared/contracts/verification-vectors.json
hybrid-question-maker/tests/conformance/test_verifiers_agree.py
tests/fixtures/legacy_007_schema_only.db
tests/test_ist_timezone.py
```

**Modified** (the 45 files outside `hybrid-question-maker/` are the Math Class IST fix plus `render.yaml`)
```
backend/ai/context.py
backend/routes/api/teacher_api.py
backend/routes/teacher/cleanup.py
backend/routes/teacher/communication.py
backend/routes/teacher/notes.py
backend/routes/teacher/question_bank.py
backend/routes/teacher/question_studio.py
backend/routes/teacher/results.py
backend/routes/teacher/students.py
backend/routes/teacher/tests.py
backend/routes/web/auth.py
backend/routes/web/notifications.py
backend/routes/web/public.py
backend/services/activity_service.py
backend/services/attendance_service.py
backend/services/deletion_queue.py
backend/services/exam_service.py
backend/services/image_service.py
backend/services/impersonation_service.py
backend/services/notification_service.py
backend/services/publish_service.py
backend/services/push_service.py
backend/services/question_library.py
backend/utils/helpers.py
backend/utils/timeutil.py
hybrid-question-maker/backend/go-orchestrator/cmd/hqm-orchestrator/serve.go
hybrid-question-maker/backend/go-orchestrator/internal/api/server.go
hybrid-question-maker/backend/go-orchestrator/internal/api/system.go
hybrid-question-maker/backend/go-orchestrator/internal/contracts/types.go
hybrid-question-maker/backend/go-orchestrator/internal/database/mongo.go
hybrid-question-maker/backend/go-orchestrator/internal/engine_manager/manager.go
hybrid-question-maker/backend/go-orchestrator/internal/scheduler/scheduler.go
hybrid-question-maker/backend/go-orchestrator/tests/api_test.go
hybrid-question-maker/backend/go-orchestrator/tests/mongo_integration_test.go
hybrid-question-maker/backend/go-orchestrator/tests/real_engines_test.go
hybrid-question-maker/backend/go-orchestrator/tests/safety_test.go
hybrid-question-maker/deployment/Dockerfile
hybrid-question-maker/engines/cpp/answer-verification/CMakeLists.txt
hybrid-question-maker/engines/cpp/answer-verification/engine.json
hybrid-question-maker/engines/cpp/answer-verification/include/protocol.hpp
hybrid-question-maker/engines/cpp/answer-verification/tests/test_protocol.cpp
hybrid-question-maker/engines/python/gemini-engine/engine.json
hybrid-question-maker/engines/python/gemini-engine/src/gemini_engine/__init__.py
hybrid-question-maker/engines/python/gemini-engine/src/gemini_engine/protocol.py
hybrid-question-maker/engines/python/gemini-engine/tests/test_engine.py
hybrid-question-maker/engines/rust/answer-verification/Cargo.lock
hybrid-question-maker/engines/rust/answer-verification/Cargo.toml
hybrid-question-maker/engines/rust/answer-verification/engine.json
hybrid-question-maker/engines/rust/answer-verification/src/lib.rs
hybrid-question-maker/engines/rust/answer-verification/tests/protocol.rs
hybrid-question-maker/frontend/css/styles.css
hybrid-question-maker/frontend/js/api.js
hybrid-question-maker/frontend/js/app.js
hybrid-question-maker/frontend/js/ui.js
hybrid-question-maker/frontend/scripts/build.mjs
hybrid-question-maker/frontend/tests/app.test.mjs
hybrid-question-maker/frontend/tests/backend.integration.test.mjs
hybrid-question-maker/shared/contracts/schemas/health.schema.json
hybrid-question-maker/tests/conformance/test_engine_conformance.py
hybrid-question-maker/tests/verify_math_class_unchanged.py
render.yaml
static/js/chat.js
static/js/hybrid_bank.js
static/js/notify-center.js
static/js/shell.js
templates/public/index.html
templates/student/leaderboard.html
templates/student/notes.html
templates/student/student_dashboard.html
templates/student/student_profile.html
templates/student/test_result.html
templates/teacher/announcements.html
templates/teacher/bank/bank_images.html
templates/teacher/student_history.html
templates/teacher/teacher_activity.html
templates/teacher/teacher_contacts.html
templates/teacher/teacher_dashboard.html
templates/teacher/teacher_student_result.html
templates/teacher/test_results_view.html
templates/teacher/upload_note.html
```

**Removed:** none.

Deliberately modified Phase 1 guard tests (they asserted "Phase 1 only", which is no longer true): API version/phase expectations, the Rust/C++/Python "phase 1 / zero algorithms / no network client" tests (the Python engine may now use the network – only in `client.py`, and the safety test enforces that), the "only these 4 operations" manifest test (now: system operations + each engine's one business operation), the collection-count test in the MongoDB integration test, and the `DeleteMany` allow-list (the new store may delete a teacher's own set questions). Their intent (no business operation through the public task endpoint, no outbound AI calls outside the Gemini engine, no writes to foreign collections) is still enforced.

## 3. Database changes and migration

* **MongoDB (existing database, existing connection):** five new HQM-owned collections – `hqm_categories`, `hqm_gen_questions`, `hqm_gen_sets`, `hqm_gen_jobs`, `hqm_test_attempts` – created and indexed automatically at start-up (idempotent; `SafeInit` still never drops or alters anything). Phase 1.1 collections, other applications' collections and all existing documents are untouched. **No migration is required.**
* Indexes: unique `(owner, kind, parent_id, name_key)` on categories; unique `(owner, text_key)` on generated questions (duplicate protection); unique `(owner, request_id)` on jobs; category/date/status indexes for search.
* **Math Class SQLite:** no schema change, no migration. New rows contain zone-aware IST timestamps; old rows are not rewritten (see `PHASE2_IST_TIMEZONE.md`). Optional new variable `MATHCLASS_LEGACY_NAIVE_TZ`.

## 4. Test results
See `PHASE2_TEST_RESULTS.md` (all numbers there come from real runs of this build).

## 5. Known limitations

1. The **live Gemini service was never called** (no key/network here). The engine was tested against a local server speaking the Gemini REST protocol. Check the model name `AI_GEMINI_DEFAULT_MODEL` and one real generation after deployment (`PHASE2_DEPLOYMENT_BN.md`, section 7).
2. **No curriculum data is shipped** – by design (no fabricated chapter lists). Teachers add or import their own lists.
3. **Verification scope:** only calculations and single equations can be verified independently; everything else is honestly UNVERIFIED. VERIFIED confirms the answer against the relation attached to the question, not the understanding of a word problem.
4. **Difficulty/syllabus fidelity** of what Gemini writes cannot be proven by software.
5. Generation runs in the web service process; a Render free-plan restart during a job marks it failed (questions already created are kept). One generation at a time per teacher; maximum 30 questions per request.
6. Test mode is teacher-operated (no student login in HQM); export of a set to a Math Class exam is not part of Phase 2. The Java export engine is unchanged and not wired in (nothing in Phase 2 needed it).
7. Old Math Class rows keep their original, zone-less times (shown as stored unless `MATHCLASS_LEGACY_NAIVE_TZ` is set).
8. Not executed here: Render, Atlas, PythonAnywhere, Docker build, real browsers/phones, Math Class `tests/browser`. One pre-existing Math Class test fails on the original upload as well.

## 6. Render deployment

No new required variable. Existing variables are kept (`HYBRID_MONGODB_URI`, `HYBRID_DATABASE_NAME`, `HYBRID_SSO_SECRET`, `GEMINI_API_KEY_1..3`, `AI_GEMINI_*`, …). `render.yaml` changed only in a comment. Push, let both services redeploy, then follow `PHASE2_DEPLOYMENT_BN.md` (health checks, a first generation, IST check). Optional for Math Class on PythonAnywhere: `MATHCLASS_LEGACY_NAIVE_TZ=UTC` if you want old zone-less rows displayed as IST.

## 7. Existing Math Class features and Teacher SSO

* Authentication, SSO (`/teacher/hybrid/launch`, the signed launch token and its exchange), exams (scoring, grace, auto-submit rules), the question bank, notifications, Image Library categories and the Hybrid Bank page were **not modified in behaviour**. The only Math Class edits are the 44 listed IST files (timestamp writing/formatting) – `tests/verify_math_class_unchanged.py` proves nothing else differs from the uploaded project.
* The complete Math Class test-suite passes (384) except the one pre-existing failure; the frontend ↔ real Go backend test signs in with a token minted by Math Class's own signer and passes.
* Not verified here: a live launch from your deployed PythonAnywhere site to the deployed Render service.

# Phase 2 – Test results (real runs, this build)

Environment: Ubuntu 24.04 sandbox, Go 1.22.2, Rust 1.75, g++ 13.3 / CMake, OpenJDK 21, Python 3.12, Node 22 (jsdom), **MongoDB 8.3.7 started locally** (conda-forge build) – so every "MongoDB" result below is against a real database server, not a mock.

| Suite | Command | Result |
|---|---|---|
| Go orchestrator (all packages, real engines, real MongoDB) | `HQM_TEST_MONGODB_URI=… HQM_REQUIRE_INTEGRATION=1 HQM_REQUIRE_ENGINES=1 go test ./...` | **109 tests passed**, 1 skipped (the helper process used by the timezone test, by design) |
| Python Gemini engine | `pytest engines/python/gemini-engine/tests` | **32 passed** |
| Rust verification engine | `cargo test --release --locked` | **8 passed** (4 protocol, 4 vectors/hardening) |
| C++ verification engine | `ctest` | **2 of 2 suites passed** (protocol; all 30 shared vectors) |
| Java export engine | `engines/java/question-export/build.sh` | passed (unchanged) |
| Rust ⇄ C++ conformance + engine contracts | `pytest tests/conformance` | **118 passed** (incl. ≈2,900 generated questions answered identically by both engines) |
| Frontend (unit, app, Phase 2 screens, against the real compiled Go backend) | `node --test tests/*.test.mjs` | **32 passed**, 0 skipped |
| Math Class (existing suite + 13 new IST tests) | `pytest tests --ignore=tests/browser` | **384 passed, 1 failed** – see below |
| Math Class unchanged except the IST files | `verify_math_class_unchanged.py <original zip>` | passed (44 listed files differ, nothing else) |
| Docker C++ stage layout | simulated (`/src` + `/shared/contracts`) then `ctest` | passed |

**The 1 Math Class failure is pre-existing and unrelated:** `test_exam_stage56::test_old_unused_add_questions_template_is_gone` fails on the *original* upload too (the stale template `templates/teacher/add_questions.html` still exists). It was left alone (not part of Phase 2). The original ZIP also lacked `tests/fixtures/legacy_007_schema_only.db`, which made 332 Math Class tests error before running; it was rebuilt from the repository's own schema and migrations 001-007 (included in this ZIP) – baseline before any change: 371 passed / 1 failed.

## What the Go tests prove (by acceptance criterion)

**Generation** – selections only (a `prompt` / `question_type` field is refused with 400); instruction contains class, subject, chapter, topic and "level N of 10 (Name)"; ten levels defined and each produces its own instruction; Level 10 carries the class-relative rules; every saved question has type MCQ, four options, one proposed answer; requested count respected, or a partial report ("2 of 5 … quota"); duplicates never saved to reach the count; malformed AI output (duplicate options, 3 options, bad letter, extra fields, garbage) never reaches the database or the verifiers; quota exhaustion/no key stops at once; repeated failures stop the job; cancel keeps what exists; restart marks jobs failed; repeated `request_id` = same job; second concurrent generation refused.

**Verification** – Rust and C++ receive identical parameters; all 11 combinations of engine outcomes map to the documented final status; disagreement ⇒ NEEDS_REVIEW; unavailable engine never ⇒ VERIFIED; an engine "confirming" a different option is downgraded; proposed answer preserved with the evidence.

**Real-engine end to end** (`TestEndToEndWithRealEnginesThroughTheHTTPAPI`, memory **and** MongoDB): the real Go server + the real Python, Rust and C++ programs; the only fake is an HTTP server imitating Google's Gemini protocol (first key answers 429 → the engine falls back to key two). Five questions → statuses VERIFIED, VERIFIED, VERIFIED (equation), UNVERIFIED (not a calculation), NEEDS_REVIEW (the AI's deliberately wrong "15 + 27 = 41": both engines independently computed 42). Then search, rename, delete-protection, test mode without answers, scoring, teacher key correction with history, authorisation, no key in any response.

**Categories** – auto classes; relationship rules (Geography chapter cannot sit under Mathematics, Class 6 subject cannot be used in Class 5); duplicates incl. 8 concurrent creations; rename keeps questions; move cascades; archive/restore; safe delete; import idempotent; search with > 20 filter combinations and Indian-day boundaries, run on memory **and** MongoDB.

**IST** – see `PHASE2_IST_TIMEZONE.md`.

## Not tested / limitations (stated plainly)

* **The live Google Gemini service was not called** (no network access to Google and no API key here). The Python engine's HTTP client, key fallback, retries, parsing and validation were tested against a local server that speaks the Gemini REST format; the real service's behaviour (model names, quota messages, thinking-level support) is unverified. The engine retries without `thinkingConfig` if a model rejects it.
* **Render itself, MongoDB Atlas, PythonAnywhere and Math Class's real SSO handshake were not exercised.** The Docker image was not built here (no Docker); each stage was built and tested natively, the C++ stage's file layout was simulated, the Dockerfile changes are two lines. Production `go.mod` resolves modules through `proxy.golang.org`, which is unreachable in this sandbox, so the Go tests ran with the repository's `go.sandbox.mod` (same source, same module versions; no dependency was added in Phase 2).
* `tests/legacy_database_compat.py` (proof that a database written by the *pre-Phase-1* module is readable) needs the **earlier upload** that still contains `engines/go/backend-orchestrator`; the Phase 1.1 ZIP does not, so it could not be run. Compatibility with existing `hqm_*` documents is covered by the existing real-MongoDB integration tests (passed) and by the fact that Phase 2 adds collections only.
* Math Class browser tests (`tests/browser`) were not run. The frontend was tested with jsdom, not in a real browser or on a phone.
* Output quality (is a Level 8 question really Level 8?) is not machine-checkable; see `PHASE2_DIFFICULTY_LEVELS.md`.

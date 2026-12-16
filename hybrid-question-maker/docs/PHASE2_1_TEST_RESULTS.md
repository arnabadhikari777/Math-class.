# HQM Phase 2.1 — Test results

All numbers below come from runs of the delivered tree in this session. "Baseline" = the uploaded Phase 2 zip, run **before any change** with the same tools.
**Nothing in this report was run against a real Gemini, OpenAI or Groq service, Render, Docker, MongoDB Atlas or PythonAnywhere** (see §4).

## 1. Summary

| Suite | Baseline (Phase 2 zip) | Phase 2.1 | Notes |
|---|---|---|---|
| Go (real engines + real MongoDB 8.3.7, `-count=1`) | ok (109 passed, 1 skipped per the Phase 2 report) | **125 passed, 0 failed, 1 skipped** top-level (+85 sub-tests passed) | the skip is `TestTZHelper`, a helper that only runs inside the timezone test's subprocess |
| Go `-race` | — | **clean** | includes the new resume / recovery goroutines |
| Go under `TZ` UTC, Asia/Kolkata, America/Los_Angeles, Pacific/Kiritimati (+14), Pacific/Pago_Pago (−11) | ok | **all 5 ok** | |
| Python AI engine | 32 passed | **299 passed** (also under 2 other `TZ`) | 32 original (2 assertions deliberately updated, see §3) + 81 provider + 186 security + 0 skipped |
| Rust verification | 8 passed | **8 passed** | shared vectors 30 → **35** |
| C++ verification (`ctest`) | 2/2 | **2/2** | `test_protocol` extended (UTF-8), `test_vectors` uses the 35 shared vectors |
| Java export | passed | **"all Java protocol checks passed"** | unchanged |
| Conformance (engine protocol + Rust-vs-C++) | 118 passed | **122 passed** | +4: permanent differential test |
| Frontend (jsdom, real compiled backend) | 32 passed | **43 passed** | +11 |
| Math Class | 384 passed, **1 failed** | **384 passed, 1 failed** (same test) | see §5 |
| Math Class unchanged | — | **223 of 224** files outside `hybrid-question-maker/` byte-identical; only `render.yaml` differs | project checker + own hash comparison |
| `gofmt` / `go vet` | — | 0 unformatted files / clean | |

## 2. What the new tests prove (and with what)

**Mocked provider endpoints.** `tests/fakeproviders.py` (Python) and `fakeProviders` (Go) are real local HTTP servers speaking the Gemini and OpenAI wire formats (and Groq's, in Python), including each provider's error bodies (one echoes the API key, as OpenAI does). The Go version *enforces* the documented request format and records violations. No credentials are needed anywhere.

Mapping to the 22 required scenarios:

| # | Scenario | Test(s) |
|---|---|---|
| 1–3 | Gemini / OpenAI / Groq success | `test_gemini_success`, `test_openai_success_uses_chat_completions_with_strict_schema`, `test_groq_success_defaults_to_json_mode` + Go e2e |
| 4–6 | key rotation per provider | `test_key_rotation_inside_each_provider[gemini\|openai\|groq]`, `test_pools_are_independent_between_providers` |
| 7 | Gemini quota → next Gemini key | `test_gemini_daily_quota_parks_the_key_for_long_and_uses_the_next_key` |
| 8 | Gemini exhausted → OpenAI | `test_gemini_exhaustion_falls_back_to_openai`, Go e2e |
| 9 | OpenAI failure → Groq | `test_openai_failure_falls_back_to_groq_and_never_loops_back` |
| 10 | all providers unavailable | `test_all_providers_unavailable_gives_one_safe_retryable_error` (bounded ≤ 24 requests) |
| 11 | fallback disabled | `test_fallback_disabled_*` (OpenAI is never called; clear message) |
| 12 | invalid key | `test_invalid_key_is_disabled_…[×3]`, `test_all_keys_invalid_…[×3]`, 403 test |
| 13 | invalid model | `test_invalid_model_is_not_retried_and_falls_back`, `…_alone_is_a_rejection` |
| 14 | HTTP 429 | Retry-After, RetryInfo, daily/billing quota (3 providers), short wait-out |
| 15 | HTTP 5xx | back-off then success; bounded failure |
| 16 | timeout | engine level (`status 0`) and a **real socket timeout** |
| 17 | malformed JSON | retried 3×, then fallback; prose-around-JSON accepted only if the extracted object is valid JSON |
| 18 | invalid MCQ | 8 invalid shapes × 3 providers: never returned (`ai_bad_output`) |
| 19 | duplicate request | Go: same `request_id` → same job (e2e); a failed call returns no question and leaves no state |
| 20 | partial generation then provider failure | Go: quota/outage mid-job → `partial`; **resume** creates only the missing ones (fast tests on both backends + real-engine e2e + restart recovery) |
| 21 | secret leakage | provider echoes keys; scanned in errors, health, protocol, subprocess stdout/stderr, all API responses, stored job/set/question documents, frontend source |
| 22 | provider-specific normalisation | OpenAI nulls, content parts, refusal; Groq `<think>`+fence, `json_validate_failed`; Gemini thought parts; truncation |

Beyond the list: structured-output ladder per model (schema → JSON → plain, temperature/reasoning/thinking dropped when refused), arbitrary slot numbers, duplicate keys, slot cap, every health state, configuration errors, env pass-through wildcards (least-privilege), contract checks (selection echo mismatch, missing fields, bad provider token → nothing saved and **no call to the verification engines**), restart recovery, resume rules, hostile search text on both backends, ignored-override-never-unready.

**Security tests (Python, 186 cases):** 39 hostile URLs (the three from the brief plus userinfo/backslash/port/IP-form/encoding tricks) × 3 providers × 4 environment modes → always the official endpoint; production ignores even a valid loopback; final-URL guard; no connection is opened for a forbidden URL; redirects (301/302/303/307/308) never reach a second server; model-name injection; key only in the auth header; silent subprocess.

## 3. Evidence that the tests can fail (mutation / sabotage checks)
Each of these was done by temporarily breaking the code, observing the *intended* test fail, and restoring:
- Python: skip validation (invalid MCQ test fails) · ignore the fallback-disabled switch · no 403 cool-down · re-introduce `startswith` (27 failures) · follow redirects (2) · loosen userinfo check (still caught by the independent second layer).
- Go: no selection-echo check · resume asks for the full count · recovery does not release the set · remove search sanitising (HTTP 500 on MongoDB) · report an ignored override as an issue (readiness test fails).
- End-to-end sabotage of the OpenAI adapter (wrong path, deprecated `max_tokens`, missing `Bearer`): the e2e fails each time (the first version of the mock server accepted anything, so this check *found a weak test*, which was then fixed).
- Frontend: make "Resume" always visible → 2 tests fail. C++: the original headers make the new differential test fail ("INVALID UTF-8 on the wire").

**Existing Phase 2 tests changed (and why).** Behavioural tests were left as they were. Changed: (a) the Python tests that point the engine at a local fake server now declare `HYBRID_ENV=testing`, because the hardened endpoint rule honours a local override only outside production (the Go e2e does the same); (b) Gemini's schema field is now `responseJsonSchema` (current API) — one assertion; (c) the Go fake engines echo the requested selection like a real engine (new contract field); (d) the `.env.example` consistency test now also scans `ai.go` and the Python config. No expectation was relaxed to make a failure disappear. Running the *unmodified* original Python tests against the new engine gave 12 failures: 10 had the single cause in (a) — confirmed by declaring the test environment and re-running before anything else was touched — and the other 2 were exactly the deliberate changes in (b) and the loopback-URL assertion in (a).

## 4. Mocked vs real — the honest table

| Area | Real in these tests | Mocked / not tested |
|---|---|---|
| Go orchestrator, Python engine (adapters, key pools, fallback, validation), Rust, C++, Java | ✔ real programs | |
| MongoDB | ✔ real `mongod` 8.3.7 (shared database, `hqm_*` collections) | Atlas |
| HTTP API, frontend logic | ✔ real compiled server; frontend in jsdom | real browsers, mobile layout |
| AI providers | | ✘ **mock servers only**; no live Gemini/OpenAI/Groq request has been made |
| Math Class SSO | ✔ tokens minted by Math Class's own signer accepted by the Go server in production mode | PythonAnywhere |
| Render / Docker | | ✘ not run. A **production-layout simulation** (the Dockerfile's directory layout, static `CGO_ENABLED=0` binary, `HYBRID_ENV=production`, real MongoDB, real engines) was booted: readiness 200 (all four engines), SSO exchange 200, `/system/status` shows every provider, CORS admits exactly the two configured origins, 0 secrets in log/status/readiness, an ignored `*_BASE_URL` gives a start-up warning only |

The same simulation is what exposed defect I1 in the bug-fix report (503 on readiness) before delivery.

## 5. Fuzzing (not part of the pass/fail counts above)
- **Rust vs C++ differential fuzz:** 3 × 2,500 cases found the C++ UTF-8 defect; after the fix 16,000 and 20,000 generated cases (about 48 % exercise confirm/contradict, with units, `₹`, `°`, `%`, thousands separators, fractions, Unicode minus) → **0 crashes, 0 disagreements**. A smaller deterministic version now runs in the conformance suite (`HQM_FUZZ_CASES` for longer runs).
- **HTTP route fuzz:** 51 routes, 1,914 hostile requests on real MongoDB (and 1,155 on the in-memory store): 0 panics, server healthy afterwards, 0 responses ≥ 500 after fix D3 (it found D3 before the fix).

## 6. Pre-existing failure (not caused by this phase)
`tests/test_exam_stage56.py::Stage56::test_old_unused_add_questions_template_is_gone` (Math Class): the uploaded zip still contains `templates/teacher/add_questions.html`. Failed identically before any change; Math Class was deliberately not touched.

## 7. Environment and reproduction
Sandbox without Docker, browsers, provider credentials or access to Go's module proxy. Installed for the run: Go 1.22.2 (apt), Rust 1.75.0, cmake 3.28.3, g++ 13.3.0, JDK 21 (javac 21.0.13.1), Node 22, Python 3.12.3, pytest 9.2.0, MongoDB 8.3.7 (conda-forge). Go modules were fetched from GitHub through the repository's `go.sandbox.mod`. These are not the exact versions of the Docker image (e.g. Rust 1.82 there), so a clean CI run on the real toolchains is still advisable.
```
cd hybrid-question-maker
bash tests/run-all.sh                       # everything (needs HQM_TEST_MONGODB_URI for the real-MongoDB tests)
# or piecemeal:
(cd backend/go-orchestrator && HQM_TEST_MONGODB_URI=… HQM_REQUIRE_INTEGRATION=1 HQM_REQUIRE_ENGINES=1 go test -race -count=1 ./...)
(cd engines/python/gemini-engine && python3 -m pytest tests -q)
python3 -m pytest tests/conformance -q
(cd frontend && HQM_ORCHESTRATOR_BIN=… npm test)
```
`tests/run-all.sh` itself was **not** executed as one script here (its steps were run individually, in chunks that fit the sandbox's per-command limit); `tests/legacy_database_compat.py` was not run (it needs the Phase 1 archive).

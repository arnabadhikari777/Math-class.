# HQM Phase 2.1 — Known limitations

## 1. Not verified against anything real
1. **No live provider call was ever made.** The Gemini, OpenAI and Groq adapters were written from each provider's official documentation as read during this
   phase and exercised only against a mock server that *enforces* the documented request format. A provider may reject something the documentation allows
   (or have changed it since). Mitigations built in: structured-output ladder, parameter drop-and-retry, strict output validation, categorised errors, health `last_success_at`.
   **First action after deploying: create one question and confirm the provider shows a "Last success".**
2. **Not run on real Render, Docker, MongoDB Atlas or PythonAnywhere.** The Docker image was not built (no Docker here). A *production-layout simulation* was run
   instead: the Dockerfile's directory layout rebuilt by hand, a static binary, `HYBRID_ENV=production`, a real local MongoDB 8.3.7, the real engines, tokens from Math Class's own signer.
   Not covered by it: running as the non-root image user, the base images' library versions, Render's networking/health-check timing, Atlas TLS.
3. **Render Blueprint `sync: false` behaviour** for variables that previously had a `value:` is documented behaviour I could not test; if a Blueprint sync asks for a value, enter the current dashboard value.
4. **Browsers:** frontend tests run in jsdom. Real-browser rendering, the mobile layout of the new "AI providers" table and screen-reader behaviour were not tested (the new card reuses the existing table/pill styles).
5. **Default model names** (`gemini-3.5-flash-lite`, `gpt-4.1-mini`, `llama-3.3-70b-versatile`) will age. Set `AI_*_DEFAULT_MODEL` explicitly.

## 2. Design limits
6. **State is per process.** Parked/disabled keys, learned model capabilities and health counters live in the engine's memory: they reset on restart (a key rejected with 401 is tried again after a restart), and two server instances would not share them. HQM is designed as a single instance.
7. **"Ready" does not mean "the key is valid".** Health is computed without calling a provider (by design: no cost, no rate-limit use). Validity is only proven by a successful generation.
8. **The AI engine serves one request at a time**, so question writing is sequential. A provider that times out consumes up to its share of the job deadline before fallback.
9. **Time per provider:** the job deadline is split between the providers still to try (minimum 15 s each); a slow-but-working provider can therefore be cut short when fallback is enabled.
10. **OpenAI uses Chat Completions**, not the newer Responses API (both are supported by OpenAI). A switch only touches `providers/openai.py`.
11. **Groq** structured output depends on the model; the default is JSON mode plus the shared validator, which is as strict but cannot constrain the model's decoding.
12. **The engine keeps the name `gemini-engine`** for deployment compatibility (see the architecture document). Cosmetic only.
13. **Resume** works for jobs that saved at least one question. A job that saved nothing has nothing to resume: start a new generation. A resumed job does not re-verify questions that already exist.
14. **Verification coverage is conservative by design.** A question that is not a plain calculation/equation, or whose options mix units, is `not_checkable` → `UNVERIFIED` rather than guessed. In a generator of well-formed arithmetic questions (3,000 samples; 15 % of them deliberately mixing units) 41 % came back not checkable — besides mixed units, mostly questions phrased with word operators ("times", "multiplied by") or notations such as `Rs.`; both engines agree on every one of them. Unchanged from Phase 2; a real teacher-facing consequence is that many questions end up `UNVERIFIED` and need the teacher's review.
15. **Last-digit variance** of the printed `computed` value between Rust and C++ for results above ~10¹⁵ (different float types). No verdict or status is affected.
16. `HYBRID_DB_ALLOW_NONEMPTY` is still *accepted* (it logs one warning) so a dashboard that still has it keeps working; it is not documented or required.
17. The search box silently drops control characters and invalid UTF-8 and caps the text at 200 characters.

## 3. Pre-existing, untouched
18. Math Class test `tests/test_exam_stage56.py::test_old_unused_add_questions_template_is_gone` fails on the uploaded Phase 2 zip (a stale template file still exists). It is unrelated to HQM and was left alone because this phase must not change Math Class.

## 4. Audit depth
19. The audit was thorough for the AI engine, the job lifecycle, configuration, the verification engines, the HTTP layer (fuzz) and time handling, and **test-and-fuzz-level only** for category management, question-set management, test-mode scoring, authorization rules, Mongo index design, the Java export and accessibility. See the bug-fix report, section G.

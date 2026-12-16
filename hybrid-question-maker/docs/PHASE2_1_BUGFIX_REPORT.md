# HQM Phase 2.1 — Bug-fix report

Every item states the **root cause**, the **fix**, and the **proof** (a test that fails without the fix — most were confirmed by temporarily restoring the broken code).
Severity is my own judgement of real-world impact. "Found by" tells how it was discovered, because not everything on this list came from reading code.

## A. Security

| # | Sev. | Finding | Root cause → fix | Proof |
|---|---|---|---|---|
| S1 | High | **Gemini base URL accepted look-alike hosts** (`http://localhost.attacker.example`, `http://127.0.0.1.attacker.example`, `http://localhost@evil.example`): the API key could be sent to an attacker. *(spec item)* | `client.py` used `startswith("http://127.0.0.1")`. Replaced by one module (`endpoints.py`): real URL parser, **exact** host match (`localhost`, `127.0.0.1`, `::1`), no user-info / query / fragment / backslash / whitespace / non-ASCII, only http(s); honoured only when `HYBRID_ENV` is `development`/`testing` (production ignores any override); a second check on the final URL right before a key is sent. Applied to all three providers. | 39 hostile URLs × 3 providers × 4 environment modes, plus an end-to-end "key never reaches a look-alike host" test per provider. Re-introducing `startswith` makes 27 tests fail. |
| S2 | High | **A redirect could forward the API key to a third party.** Found while fixing S1; not in the brief. | `urllib` follows redirects and **re-sends custom headers** (`x-goog-api-key`, `Authorization`) to the target (a `307/308` keeps the body too). `client.py` now uses an opener that never follows redirects; a 3xx is reported as `unexpected_redirect`. | Test with a redirecting server and a "thief" server (301/302/303/307/308): the thief receives nothing. Using the default opener makes 2 tests fail. |
| S3 | Medium | **Model name was interpolated into the request URL path without validation** (an invalid name was only *reported* in health, then used anyway). | Strict per-provider validation + URL quoting; an invalid name is replaced by the built-in default and reported. Go refuses to start on an invalid model name. | 8 injection strings (`../../v1beta/files`, `?key=1`, `#`, newline …). |
| S4 | Low | Provider error text could echo a key (OpenAI does: "Incorrect API key provided: sk-…"). | Errors, health and logs are built only from categories/counts; provider text is used only for classification and masked. | Mock providers echo the key in every error; the key is absent from errors, health, protocol output, stdout/stderr of a real engine subprocess, API responses and stored documents. |

## B. Data integrity and job lifecycle

| # | Sev. | Finding | Root cause → fix | Proof |
|---|---|---|---|---|
| D1 | High | **After a restart (routine on Render's free tier) a question set stayed "generating" for ever**, so `StartTest` refused it (`ErrBusySet`); a job that had saved questions was labelled "failed"; a set with zero questions was never removed. | `InterruptActiveJobs` only flipped the job to `failed`. New `genbank.RecoverInterrupted` (used at start-up) recounts what is really saved: questions saved → job `partial`/`completed` and the set released with true counts; nothing saved → job `failed` and the empty set removed. Its error was also silently swallowed at start-up (a failure would have left jobs "running" and blocked that teacher): now logged, with the old primitive as fallback. | Test on **memory and real MongoDB**: precondition (set unusable) → recovery → set usable again; fails if the set is not released. |
| D2 | Medium | **A job that stopped early could not be continued**; the only way to get the missing questions was a new job. *(spec: "resume only the remaining count")* | `POST /generation/jobs/{id}/resume` + UI button: same job id, same set, same `request_id`; creates `requested − saved` questions; existing texts go in as "do not repeat"; numbering continues; refused for jobs with nothing saved or nothing missing; one generation per teacher still enforced; a repeated call returns the running job. | Fast tests on both backends (only the missing calls are made; originals untouched; numbering/duplicates; busy rules; ownership) and the real-engine end-to-end test. |
| D3 | Medium | **A search box could cause HTTP 500 on MongoDB.** `q` with a NUL byte or invalid UTF-8 reached a regular expression, which MongoDB rejects. Memory store accepted it, hiding the bug. | `cleanSearch` at the three search entry points (categories, generated questions, question bank): drop invalid UTF-8 and control characters, collapse whitespace, cap 200 characters. Behaviour is identical on both backends (`Frac%00tions` still finds "Fractions"). | **Found by route fuzzing on real MongoDB.** Regression test on both backends; fails (500) without the fix. |

## C. Verification engines

| # | Sev. | Finding | Root cause → fix | Proof |
|---|---|---|---|---|
| V1 | Medium | **The C++ engine emitted invalid UTF-8** when an option contained a non-ASCII character (`₹` is fine, but `°`, `√`, `π`, `½`, Devanagari digits …): it wrote only the *first byte* of the character into its evidence text. Go silently turned it into `�` (corrupted evidence shown to teachers); any strict JSON reader rejects the line. Rust printed the whole character, so the two "independent" engines also differed. | The tokenizer was byte-oriented (`… + c + …`). Now reports the whole UTF-8 character, **and** `json_escape` validates UTF-8 and substitutes U+FFFD for malformed bytes so no input can ever make the engine emit invalid JSON. | **Found by differential fuzzing** (Rust vs C++, 20,000 generated cases + 16,000 earlier, 0 remaining disagreements). C++ unit tests, 5 new shared vectors used by *both* engines' tests, and a permanent differential test in `tests/conformance`. The new test fails on the original code ("INVALID UTF-8 on the wire"). |

*Not a bug (documented):* for results beyond ~10¹⁵ the printed `computed` value can differ in its last digit between the engines (`f64` vs `long double`). Verdicts use a 1×10⁻¹³ relative tolerance and the orchestrator never compares the text, so no status is affected.

## D. Configuration and documentation

| # | Sev. | Finding | Fix |
|---|---|---|---|
| C1 | Medium | `.env.example` said Gemini "only loads and validates keys, no request is ever sent", told the operator the database name "must start with `hybrid`", and documented the deprecated `HYBRID_DB_ALLOW_NONEMPTY`. | Rewritten (all providers, final variable names). The consistency test now scans Go **and** the Python engine's config, expands per-provider names, and fails on any stale phrase. The code still tolerates the deprecated flag (one warning) for dashboards that have it. |
| C2 | Low | `requirements.txt` claimed "Nothing in this engine imports an HTTP client"; the root README described the engine as "no request is ever sent"; operator guides were Gemini-only. | Corrected; superseded guides carry a banner pointing to the new Bengali guide. |
| C3 | Medium | `render.yaml` listed the Gemini model/thinking/structured/token values as `value:`, which a Blueprint sync re-applies, **overwriting what an operator set in the dashboard**. | Those four are `sync: false` (the dashboard owns them); new optional AI settings are documented as comments and intentionally *not* declared. |
| C4 | Medium | Go counted only 10 Gemini key slots and reported `requests_made: 0` (hard-coded); user-facing messages said "Gemini API key"; the response schema pinned `"provider": "gemini"` and `key_slot ≤ 99`. | Provider-neutral config, counting and messages; schema accepts any registered provider token; real `requests_made` from the engine; any slot number. |
| C5 | Medium | Engine manifests allowed only exact environment names, so an unbounded number of key slots could not reach the engine. | `PREFIX*` patterns (prefix ≥ 8 characters, enforced in the schema *and* the process manager, uppercase names only, de-duplicated); least privilege kept (tested: unrelated `HYBRID_*`/`*_SECRET*` never pass). |

## E. Defects introduced and caught during this phase (for transparency)

| # | Finding | How it was caught |
|---|---|---|
| I1 | **An endpoint override that production correctly ignores made the AI engine report `degraded`, so `/health/ready` answered 503** (the orchestrator treats degraded as not ready; on Render that takes the service out of rotation because of a harmless leftover variable). Only the `*_BASE_URL` case is engine-only (Go already rejects every other bad value at start-up). | Booting the real binary in the Dockerfile's layout in production mode. Now a *notice* (start-up warning in Go; `ai.notices`), never an issue. Regression tests at the Python and Go (real engine + manager) levels; the Go test fails against the old behaviour. |
| I2 | Several of my own first-draft tests and scripts were wrong (substring collisions, global counters, a mock server that accepted any URL, a background-process `$!` mistake that made a "passing" run talk to a stale server). | Mutation checks and sabotage runs: each important test was made to fail by breaking the code it guards. The mock-provider server now **enforces the documented wire format** and the e2e test fails if the OpenAI request is malformed. |

## F. Audited, no defect found
- **IST / time:** `timeutil` reviewed (UTC storage, IST display and day filters, no `time.Local`, calendar arithmetic, no manual +5:30); every `time.Now()` is UTC or an instant. The whole Go suite passes under `TZ` = UTC, Asia/Kolkata, America/Los_Angeles, Pacific/Kiritimati (+14), Pacific/Pago_Pago (−11). The Phase 2 midnight-boundary/6-timezone tests still pass.
- **HTTP layer:** 51 routes × ~1,900 hostile requests (malformed/oversized/odd-typed bodies, wrong content types, odd ids, hostile query strings) on the in-memory store and on real MongoDB: no panic, no hang, no 5xx except D3. `go test -race`: clean.
- **Math Class:** 223 of 224 files outside `hybrid-question-maker/` are byte-identical to the uploaded zip; the only change is `render.yaml`. Its test suite result is unchanged (see the test report).

## G. Audit scope — what was and was not examined
The brief asks for a complete audit of five areas. **I did not read every line of every area**; this is what was actually done, so you can judge the remaining risk:
- **Deep:** Python AI engine (rewritten); Go generation service, job lifecycle, restart recovery, engine env handling, config, system status; verification engines (differential fuzz + review of the failing paths); contract schemas; `.env.example`/Render/Docker/README consistency; frontend generate/system/question views (changed parts).
- **By test and fuzz only (no line-by-line review):** category CRUD/search/filter logic, Question Set operations, test-mode submission and scoring, authentication/authorization, Mongo indexes, Java export, frontend search/filters, accessibility/mobile layout. These areas' existing tests (Go 100+, frontend 43, conformance) pass and the route fuzz found nothing but D3, but absence of failures is not a proof of absence of bugs.
- **Not possible here:** real browsers (frontend tests use jsdom), real providers, Docker, Render, Atlas, PythonAnywhere.

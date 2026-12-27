# 3. Security test report (Layer 10 / Stage D-E)

Environment: Python 3.12 sandbox, Flask 3.1.x / Werkzeug 3.1.x, `pytest`. Every test runs against a **temporary copy** of the project
with its own SQLite database (`tests/appcase.py`). Nothing was run against a live server or a real PythonAnywhere account.

## 3.1 Totals (final run, `python -m pytest tests -q --ignore=tests/browser -rs`)
| | Baseline (original ZIP) | After upgrade |
|---|---|---|
| Passed | 735 | **817** |
| Failed | 0 | **0** |
| Skipped | 10 | **10** (same ones: need `node` + `jsdom`/`katex`, or an env flag) |
New security tests: **82** (5 files, all passed). Existing tests changed: 4 files, 5 assertions (see report 2).

## 3.2 New tests by file
| File | Tests | What was executed |
|---|---|---|
| `test_sec_auth_sessions.py` | 21 | Argon2id for new hashes and upgrade-on-login; wrong password / unknown account answer identically; account lockout then recovery; IP lockout; teacher lockout + critical event for success-after-failures; session fixation (planted session data and `jti` discarded); stolen cookie dead after logout; password change ends other devices; unstamped legacy sessions are stamped not logged out; session age limit; browser change rejected while a browser *update* is accepted; teacher session ends when credentials change; `TEACHER_PASSWORD_HASH` wins over plain; pending-registration overwrite blocked, owner may edit; reset OTP hashed, single use, logs out all devices; OTP burned after wrong guesses; cross-origin / `Origin: null` POST blocked even with valid CSRF token; repeated 401s -> events -> **temporary IP block (429 + Retry-After)** that lifts; id-guessing detection; CSRF failure logged; log redaction; forged `X-Forwarded-For` not stored |
| `test_sec_authz_idor.py` | 16 | Student A vs student B: doubt (view/delete/AI messages), AI conversations (read/rename/delete, list), chat (read/poll/send/clear/edit/delete/hide/history/file/video), results/PDF, other-class tests and notes; members can still use their chat; parameter tampering (`student_id`, `class_name`, `is_blocked`, `is_teacher`, `email`, `password_hash`...); hostile ids (`0`, `-1`, huge, `1e3`, NUL, SQL, traversal); student cannot use teacher features; teacher "view as student" is read-only and not teacher; **signed-id tokens** (purpose binding, tamper, owner-only); **route matrix over all 214 routes**: 211 anonymous method-checks refused, 131 student->teacher checks refused, 80 teacher->student-only checks refused, every route classified (a new unclassified route fails the test), **PUT/DELETE/PATCH on every path not allowing them = 405** (+ `TRACE`) |
| `test_sec_files_and_exposure.py` | 18 | Uploads: `.php/.exe/.html/.svg/.sh`, HTML-as-PDF, polyglot PDF, fake docx, `.png` with PHP, `shell.php.jpg`, backslash names, `a.pdf.exe`, oversize, fake image MIME; good PDF/docx stored under random names, attachment + nosniff + no-store, non-members get 404; teacher note upload accept/reject + class-guarded download + hostile stored name; path helper; **21 path-traversal/private-file URLs** (`/.env`, `/.secret_key`, `/database.db`, `/static/..%2f.env`, ...) never served; no secret in `static/` or `templates/`; pages/APIs never contain hashes or the teacher password; security headers on pages/API/errors/static; CSP nonce fresh per response and on every inline script; HSTS + HTTPS redirect when forced; error pages show no stack trace/path (500 forced); no open redirect (8 URLs + helper with 6 hostile values); stored and reflected XSS payloads escaped; **8 SQL-injection payloads** against login, teacher login, reset and 14 search endpoints; static scan that every dynamic SQL statement is on the reviewed list |
| `test_sec_infra.py` | 20 | Backup consistent/private/restorable; tamper, missing manifest, wrong key refused; encrypted backup has no plain text and no leftover plain copy; pruning; corrupt source refused; **CLI scripts end-to-end**; debug-on-hosted refused, weak-secret warnings; file permissions tightened; **secret-key rotation** with fallbacks (old cookie accepted with fallback, dead without); `.env` hash with `$` parses; redaction rules (10 secret shapes); rotating log + retention purge; critical-alert e-mail once/hour and without secrets; password helper edge cases; `ALLOWED_HOSTS`; malformed requests (414, NUL, TE+CL); cookie flags; proxy-hop setting; Teacher > Security page (teacher only); migration 029 up/down idempotent |
| `test_sec_ratelimits.py` | 7 | Login limiter blocks the right password too; forgot-password limit; identical answers for real and unknown e-mail; 40 reset-code guesses all fail and are logged; OTP resend cooldown; contact-form limit and length/e-mail validation; oversized upload -> 413 JSON |

Flakiness: the five new files were run repeatedly (3 full repetitions + 8 repetitions of the infrastructure file) with identical results. One flaky assertion was found and fixed during the final clean-extract run (a 3-letter plain-text marker can appear by chance inside base64 ciphertext; now a 31-character marker is used).

## 3.3 Other checks executed (not pytest)
* `pip-audit` on the **original pins**: 21 advisories in 4 packages. On the **new** `requirements.txt`: 0 open + 1 accepted (Pillow, documented).
* `bandit -r backend app.py scripts`: 0 high that matter (1 high = SHA-1 required by Cloudinary's signature), medium = 71 string-built SQL (reviewed, 1.4 of report 1), 1 `0.0.0.0` (fixed), 1 restricted `urlopen`.
* `scripts/scan_secrets.py`: first run flagged the docstring in `image_store.py` (fixed) and test fixtures (excluded by design); final run "No secrets found".
* `scripts/security_preflight.py --audit`: 0 FAIL on the project copy (WARNs = no `SECRET_KEY` in this sandbox, `uploads/` mode).
* Migration 029 applied on a migrated copy and rolled back with `python -m backend.db.migrations rollback 029_security_events`: table gone, `students` rows unchanged.

## 3.4 NOT run / not verified (be aware)
* `tests/browser/*` (needs a real browser) and the 10 `node + jsdom` tests: **not run**; the new CSP/headers were verified by reading response headers, **not in a real browser**. The only CSP change is the extra `upgrade-insecure-requests` (HTTPS only).
* No test on a real PythonAnywhere account, with real SMTP, Cloudinary, Gemini or push services (mocked).
* Argon2id speed on the PythonAnywhere free CPU was not measured (the OWASP-minimum parameters were chosen to keep it light).
* No external/manual penetration test, no fuzzing, no load test. Hybrid Question Maker and Chat Status Engine internals not tested.
* Replaying a stolen cookie *from a different network on the same browser family* cannot be detected by design (see unresolved risks).


---
# 3.5 FINAL AUDIT RUN (Dec 26 2026) - supersedes the totals in 3.1 and the "not run" list in 3.4 where they differ

Environment: Python 3.12, fresh venv from `requirements.txt` + `pytest`, `pip-audit`, `playwright`, `pyyaml`; Node 22 with `jsdom`, `katex`, `mathjax-full` (kept OUTSIDE the project; `NODE_PATH` points to them). Command: `python -m pytest tests -q --ignore=tests/test_mobile_layout_stage6.py`.

| | Original ZIP | Final project |
|---|---|---|
| Passed | 737 | **819** |
| Failed | 1 (`test_chat_stage5::test_70_chat_screen_in_jsdom`) | **1 - the same test, pre-existing** |
| Skipped | 1 | 1 (needs `ENGINE_FIXTURE_OUT`) |
| Python compile (`compileall`) | - | OK |

* The 82 `test_sec_*` tests were run 3 more times in a row: 82/82 each time.
* The 10 jsdom/katex tests that were "not run" before **were run** now (they pass, except the pre-existing failure above).
* **Honesty note on flakiness:** one early full run reported "3 failed"; the failing names were not captured, and 3 later complete runs (one of them on the final tree) showed only the pre-existing failure. The cause was not identified; treat the full suite as *mostly* but not provably deterministic. Re-run it on your side.
* `tests/test_mobile_layout_stage6.py` (6 Playwright tests): **NOT VERIFIED** - Chromium could not be downloaded here.
* `pip-audit -r requirements.txt`: 1 finding, Pillow 13.0.0 CVE-2026-137940, no fixed version (accepted, see risks R23). Everything else clean.
* `scripts/scan_secrets.py`: "No secrets found". `scripts/security_preflight.py` on a clean environment: 3 PASS, 2 WARN (no SECRET_KEY set; `uploads/` mode), **0 FAIL**.

## 3.6 Independent checks done in the final audit (not part of pytest)
1. **Migration on a prod-like database:** the ORIGINAL code created and seeded a database (28 migrations); the final code was started against a copy. Result: only new table `security_events` + the `schema_migrations` row were added; every other table's rows hash-identical before/after; a second start applied nothing; an old scrypt-hash student logged in (302 to /dashboard); with the default `PASSWORD_REHASH_ON_LOGIN=0` the hash is left untouched. `rollback 029_security_events` removed only that table, `students` untouched.
2. **Route probe, all 214 routes anonymously** (all methods): only `/`, `/manifest.json`, `/sw.js`, `/api/push/public-key`, `/api/v1/health` answer 200 (all intended public; health shows `database: ok` only); the one anonymous POST that does not go to login (`/doubts/<id>/delete`) is refused by CSRF and redirects home.
3. **Traversal/private files:** `/.env`, `/database.db`, `/static/../app.py`, `/static/%2e%2e/database.db`, `/uploads/...` -> 404; 20-digit id -> 404 (no 500).
4. **Headers on /login:** CSP with per-request nonce, `script-src-attr 'none'`, X-Frame-Options SAMEORIGIN, nosniff, strict Referrer-Policy, `Cache-Control: no-store`.
5. **Startup scenarios** (simulated PythonAnywhere via `PYTHONANYWHERE_DOMAIN`): no new variables -> starts; `FLASK_DEBUG=1` -> refused; `STRICT_STARTUP=1` with nothing configured -> refused (intended); STRICT with SECRET_KEY, ALLOWED_HOSTS, FORCE_HTTPS, teacher hash -> starts; garbage values for `TRUSTED_PROXY_COUNT`, numeric limits, flags -> starts with defaults.
6. **Encrypted backup:** key generation, backup (integrity checked, manifest), verify-only restore, wrong key refused, `--apply` restore with automatic pre-restore safety copy, `integrity_check` ok afterwards.
7. HQM and Chat Status Engine: `diff -r` of both folders against the original ZIP = **identical**.

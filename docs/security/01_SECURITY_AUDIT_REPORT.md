# 1. Baseline security audit (Stage A) - Math Class, uploaded `Math-class_-main.zip`

Date of audit: 25 Dec 2026. Method: reading the code of the Math Class application (`backend/`, `templates/`, `static/js`,
`scripts/`), running the existing suite, and probing all 214 routes as *anonymous*, *student* and *teacher*.
**Not audited in depth:** the internals of `hybrid-question-maker/` (Go/Python/C++/TypeScript, runs on Render) and
`chat-status-engine/` (Go/Rust, Vercel). Only the Math Class side of those two integrations was reviewed. They were not modified.

Baseline before any change: **735 passed, 10 skipped** (`pytest tests --ignore=tests/browser`). The 10 skips need `node`+`jsdom`.

## 1.1 Architecture found
Flask 3.0.3 single process (`app.py` -> `backend/bootstrap.py`), SQLite (`database.db`, additive migrations `m001`..`m028` with an
automatic backup), client-side signed cookie sessions + a server-side revocation list (`revoked_sessions`) + per-student
`session_version`. Two roles only (teacher = credentials in `.env`, student = `students` table). Private chat documents and
teacher PDF notes live in `uploads/` (not under `static/`); pictures go to Cloudinary. AI providers are called server-side.

## 1.2 Protections that already existed (verified, not assumed)
| Area | What was verified |
|---|---|
| CSRF | Per-session token on every POST/PUT/PATCH/DELETE (`middleware/security.py`); exempt only `api_chat_push_ack` (signed token) |
| CSP / headers | Nonce-based `script-src`, `object-src 'none'`, `frame-ancestors 'self'`, nosniff, X-Frame-Options, Referrer-Policy, COOP, HSTS when HTTPS forced, `Cache-Control: no-store` on private pages |
| SQL | Every user value is bound with `?`; the dynamic parts of SQL (`WHERE` fragments, column lists, table names) are fixed strings in code (reviewed, see 1.4) |
| Sessions | New session on login (`session.clear()`), `jti` revocation on logout, `session_version` bump on password change/reset, HttpOnly + SameSite=Lax + Secure (when HTTPS forced) |
| OTP / reset | 6-digit code stored as HMAC, 10-min expiry, 5 attempts, resend cooldown, single use, generic answers (no account enumeration by message) |
| Authorisation | `student_login_required` / `teacher_login_required` / `student_api` / `teacher_api`; class guard for tests/notes (`middleware/guards.py`); chat membership checks in `chat_service` |
| Files | Extension + signature check, `secure_filename`, random stored names, private folder, download as attachment (`chat_files`, `note_storage`) |
| Hybrid SSO | HS256 launch token, 60 s lifetime, `jti` (single use verified on the Hybrid side - not audited) |

## 1.3 Findings (severity as judged for this application)
| # | Sev. | Finding | Where | Status after upgrade |
|---|---|---|---|---|
| F1 | **High** | Pinned dependencies with **21 known advisories** (pip-audit): Flask 3.0.3 (2), Werkzeug 3.0.3 (11), python-dotenv 1.0.1 (2), requests 2.31.0 (6; `requests>=2.31` is a range - 6 apply only if the server resolved the minimum) | `requirements.txt` | Fixed: ranges that resolve to patched versions; re-audited: 0 open except 1 reviewed transitive (see 1.5) |
| F2 | **High (if real)** | Documentation block in a Python docstring contained values shaped like a real Cloudinary API key (15 digits) and secret | `backend/services/image_store.py` | Replaced by placeholders. **Verify in the Cloudinary dashboard and rotate if those were real** (the value is in the old ZIP / git history) |
| F3 | Medium | Teacher password only as plain text in `.env`; no teacher account lockout; teacher sessions never ended when credentials changed; no session age limit | `teacher_auth_service.py`, `routes/web/auth.py` | Fixed |
| F4 | Medium | No per-account student lockout (only 10 requests/10 min per IP); login timing revealed whether an account exists (hash computed only for existing accounts) | `routes/web/auth.py` | Fixed |
| F5 | Medium | Unverified registration could be overwritten by anybody who typed the same e-mail (replaced the pending password/name; the real owner could then verify an account that has the attacker's password) | `routes/web/auth.py` register | Fixed (30-minute hold, same browser may edit) |
| F6 | Medium | Raw `X-Forwarded-For` header stored in `login_history` and impersonation log (client-controlled, unbounded) | `auth.py`, `teacher/students.py` | Fixed (address after ProxyFix only) |
| F7 | Medium | "Login as student" session and the teacher session after leaving it had no `jti`, so a copied cookie could not be revoked by logout | `teacher/students.py`, `auth.py` | Fixed |
| F8 | Medium | No Origin/Referer check on state-changing requests (CSRF token was the only layer) | - | Fixed |
| F9 | Medium | A number larger than 64 bits in any `<int:id>` URL (e.g. `/doubts/99999999999999999999`) raised `OverflowError` = HTTP 500 on **every** ID route | all routes | Fixed (central converter, now a 404) |
| F10 | Low | PDF check accepted `%PDF-` anywhere in the first 1 KB (script/HTML polyglot) | `note_storage`, `chat_files` | Fixed (must start the file) |
| F11 | Low | No handlers for 400/403/405/429 or unexpected exceptions (framework default pages); 413 on API uploads answered with a redirect | `middleware/errors.py` | Fixed (generic page / JSON, details only in server log) |
| F12 | Low | ProxyFix hop count hard-coded; no Host-header allow-list; no URL-length / null-byte / `Transfer-Encoding`+`Content-Length` guard | `core.py` | Fixed (configurable, opt-in allow-list) |
| F13 | Low | No security event log, no attack detection, no alerting | - | Added |
| F14 | Low | No backup integrity verification / encryption / safe restore procedure (only a plain copy) | `db/migrations.py` | Added (`secure_backup.py`, `secure_restore.py`) |
| F15 | Low | `app.run(host="0.0.0.0")` for local runs (debug server reachable from the network) | `app.py` | Fixed (127.0.0.1 by default, `HOST=` to override) |
| F16 | Low | Contact form without length / e-mail validation | `routes/web/public.py` | Fixed |
| F17 | Low | `LIKE` search in Login Activity did not escape `%` `_` | `routes/web/doubts.py` | Fixed |
| F18 | Low | Sequential ids in doubt URLs | - | Added signed ids for doubt pages (defence in depth only) |
| F19 | Info | Migration `m027_teacher_chat` is imported but not in the `MIGRATIONS` list (teacher chat tables are created elsewhere) | `db/migrations.py` | Not changed; noted |

## 1.4 SQL review
All `execute()` calls whose SQL is not a plain literal were listed (103 functions). Every one that is reachable from an HTTP
request was read; user text is always bound (`?`) and `LIKE` text is escaped with `escape_like`; the interpolated parts are
constants (`VISIBLE_SQL`, `RELEASED_SQL`, `ORDER_SQL`, fixed `WHERE` fragments, table names from tuples, `?` placeholder lists).
Migrations / schema helpers interpolate fixed table and column names. **Result: no injectable query was found.** The list is
frozen in `tests/security_sql_review.json`; a test fails when a *new* dynamic statement appears, so a human must review it.
(Bandit reports these as B608 "string-built SQL": 71 hits, all in this reviewed set; one B324 SHA-1 is the Cloudinary-mandated
upload signature, one B310 `urlopen` is restricted to `https://res.cloudinary.com/`.)

## 1.5 Dependency scan after the upgrade
`pip-audit -r requirements.txt`: **0 open**, 1 accepted - Pillow 13.0.0 CVE-2026-137940 (ImageMath crash on a crafted TIFF; Pillow is
only pulled in by matplotlib/reportlab, the app never calls ImageMath or opens user images with Pillow; no fixed version existed).
Recorded with reasoning in `SECURITY_ACCEPTED_VULNS.txt`. `hybrid-question-maker/backend` has its own `requirements.txt` that still
pins Flask/Werkzeug/python-dotenv 3.0.3/3.0.3/1.0.1 - **not modified** (instruction: do not touch Hybrid); see unresolved risks.

## 1.6 Route probe (baseline)
214 routes (excluding `/static`). Anonymous requests to every non-public route were redirected to login or answered 401/403;
student sessions were refused on teacher routes; teacher-only sessions were refused on student routes. No missing
authentication was found; the weaknesses were the ones in the table above. The probe is now an automated test (see report 3).

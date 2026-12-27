# 2. Implementation report - the 10 security layers

All new security code is centralised in **`backend/security/`** and wired in once (`backend/bootstrap.py`). Nothing was removed
and no existing feature was rewritten. Defaults are safe; every threshold is an optional `.env` setting (see `.env.example`).

## Layer 1 - Authentication
* **Argon2id** (`argon2-cffi`, OWASP minimum profile m=19 MiB, t=2, p=1) for every new/changed password; old Werkzeug scrypt/pbkdf2 hashes
  keep verifying and are re-hashed after the next correct login ONLY when `PASSWORD_REHASH_ON_LOGIN=1` (default 0). Without the package the site falls back to scrypt (one warning). All password writes (register, reset, change, teacher reset/admit) use `hash_password`.
* Brute force: **per-account** (8 failures / 15 min) **and per-IP** (20) lockouts for students, separate teacher lockout (8); locks are temporary and a successful e-mail OTP reset clears them; the locked response is the same for right and wrong passwords. Stored in the existing `rate_limit_hits` table (no Redis); account names are hashed in bucket names.
* No user enumeration by timing (dummy hash for unknown accounts); OTP flow unchanged and re-verified (HMAC-stored, single use, burned after 5 wrong tries, cooldown).
* Registration: a pending (unverified) registration cannot be overwritten by another browser for 30 minutes.
* Sessions: fresh session on login (fixation), `iat` stamp + **absolute age limit** (teacher 7 days, student 30 days, configurable), **browser-family binding**, teacher session bound to a fingerprint of the current teacher credentials (changing `.env` credentials or `SECRET_KEY` ends it), impersonation and its exit now create revocable sessions, logout revokes the `jti`, password change/reset bumps `session_version` (all other devices out).
* Teacher: `TEACHER_PASSWORD_HASH` (Argon2id via `scripts/make_teacher_hash.py`) wins over the plain `TEACHER_PASSWORD`; both stay supported.

## Layer 2 - URL & API security
* Routes unchanged; authorisation verified for **every route and method** by an automated matrix (report 3). Added: central 64-bit ID converter (F9), `sid` converter = **signed opaque ids** bound to a purpose (applied to student doubt pages; old numeric links keep working unless `OPAQUE_IDS_ACCEPT_LEGACY=0`). Tokens never replace ownership checks - a test proves another student holding a valid token still gets a 404.
* HTTP-method abuse: unsupported methods answer 405 on all 214 routes (tested), `TRACE` refused. Origin/Referer check on state-changing requests. Malformed-request guard (null byte, URL > 4096, `Transfer-Encoding`+`Content-Length`).

## Layer 3 - Database
* Parameterised SQL confirmed (1.4) + regression guard test. `chmod 600` on `database.db`, `.env`, `.secret_key` and `700` on private folders at startup.
* **Backups:** `scripts/secure_backup.py` = SQLite online backup -> `integrity_check` -> SHA-256 manifest -> optional Fernet encryption (`BACKUP_ENCRYPTION_KEY`) -> owner-only files -> pruning. `scripts/secure_restore.py` verifies first, defaults to *verify only*, `--apply` keeps a safety copy of the current DB and replaces atomically. Tampering, wrong key, missing manifest and corrupt source are refused (tested).
* Migration **029** is additive (one new table `security_events`); rollback tested.

## Layer 4 - Web application
* CSRF + Origin check; CSP unchanged except `upgrade-insecure-requests` when HTTPS is forced; no inline-script weakening; `Permissions-Policy` extended; `Cross-Origin-Resource-Policy: same-origin` on private responses; `X-Permitted-Cross-Domain-Policies`; HSTS lifetime configurable.
* Output escaping verified (Jinja autoescape, no `|safe`/`Markup`; frontend JS builds DOM with `textContent`; the 3 `innerHTML` uses are static strings). Stored/reflected XSS payload tests pass.
* No open redirects (`next` is not used; `safe_back/safe_next` tested with hostile values). Errors: generic page/JSON for 400/403/404/405/413/429/500 and any unexpected exception - details only in the server log.
* Input limits added to the contact form.

## Layer 5 - Roles
Two roles kept, no Admin. Server-side checks verified for every route (matrix), role cannot be forged by form/JSON fields (tested with `is_teacher`, `class_name`, `student_id`, `is_blocked`...), impersonation sessions are student sessions and cannot reach teacher pages or write APIs.

## Layer 6 - Files & media
PDF signature must start the file (notes + chat); path helper rejects `\`, NUL, `.`/`..`; stored note names are re-checked before download; tests cover executables, HTML/SVG, polyglots, double extensions, traversal names, oversize, fake MIME for pictures, download headers (attachment, nosniff, no-store) and non-members. Existing files were not touched or moved.

## Layer 7 - Secrets & environment
`scripts/scan_secrets.py` (never prints values; pre-commit capable), `scripts/security_preflight.py`, startup validation (`backend/security/startup.py`: **refuses to start with debug on a hosted server**, warns on weak/missing `SECRET_KEY`, plain teacher password, HTTPS off; `STRICT_STARTUP=1` turns warnings into errors), `SECRET_KEY_FALLBACKS` rotation (tested), log redaction filter, `.gitignore` (`logs/`, `*.log`, `*.enc`), documented `.env.example`, secrets scan of `static/` and `templates/` in the test-suite, F2 cleaned.

## Layer 8 - Monitoring & attack detection
`security_events` table + rotating `logs/security.log` (1 MB x 5, owner-only, redacted, 90-day table retention, newline-injection safe). Detects: repeated failed logins, lockouts, logins from a new address or from 3 addresses within 10 minutes, teacher login after many failures (**critical**), refused (401/403) requests and bursts, CSRF/Origin failures, **id-guessing (15 not-found numbered resources in 5 min)**, abnormal API failure rates, bad Host / malformed requests. Strike counter -> **temporary IP block** (40 strikes/10 min -> 15 min, HTTP 429 + `Retry-After`, never for a logged-in teacher, health check exempt). Critical events e-mail one alert per kind per hour (if mail is configured). Teacher page **Teacher > Security** lists events. No Redis, no background worker.

## Layer 9 - Infrastructure
`TRUSTED_PROXY_COUNT`, `ALLOWED_HOSTS`, HSTS options, secure/HttpOnly/SameSite cookie settings verified by test, safe error pages, debug guard, dependency upgrade + scan + accepted-risk file, CI workflow (`.github/workflows/security.yml`), backup/restore, dev server bound to localhost. Nothing needs Docker, root, paid services or a permanent worker.

## Layer 10 - Testing
82 new tests (report 3) + the whole existing suite.

## Existing tests changed (4 files, disclosed)
| File | Change | Why |
|---|---|---|
| `test_backend.py` | expected migration set + `029_security_events` | the upgrade adds exactly one additive migration |
| `test_profile_stage1.py`, `test_settings_stage3.py` | password checked with `backend.security.passwords.verify_password` instead of Werkzeug's `check_password_hash` | new hashes are Argon2id; old hashes still verify through the same helper |
| `test_security_stage7.py` | hash-format regex also accepts `$argon2id$` | same reason |
No test was deleted or weakened otherwise.

## Behaviour changes users may notice
1. Student: 8 wrong passwords lock that account for up to 15 min (reset by e-mail unlocks). 2. Teacher must log in again after 7 days and whenever `.env` credentials / `SECRET_KEY` change. 3. Another browser cannot overwrite a half-finished registration for 30 min. 4. A cookie that moves to a different *browser family* is rejected. 5. Cross-site POSTs are refused (set `TRUSTED_ORIGINS` if a legitimate other site must POST here). 6. PDFs must really start with `%PDF-`. 7. Doubt links now carry signed ids (old links still work). 8. `python app.py` listens on 127.0.0.1 only (`HOST=0.0.0.0` for phone testing). 9. Newer Flask/Werkzeug/requests/dotenv versions (`pip install -r requirements.txt`).

# 4. Modified and new files

Compared with the uploaded `Math-class_-main.zip`. `hybrid-question-maker/`, `chat-status-engine/`, `static/`, uploads and all other templates are **unchanged**. No file was deleted.

## New (25)
```
backend/security/__init__.py        backend/security/passwords.py     backend/security/redaction.py
backend/security/events.py          backend/security/throttle.py      backend/security/hardening.py
backend/security/startup.py         backend/security/idcodec.py       backend/security/backup.py
backend/db/m029_security_events.py  backend/routes/teacher/security_center.py   templates/teacher/security.html
scripts/make_teacher_hash.py        scripts/scan_secrets.py           scripts/secure_backup.py
scripts/secure_restore.py           scripts/security_preflight.py
.github/workflows/security.yml      SECURITY_ACCEPTED_VULNS.txt       tests/security_sql_review.json
tests/test_sec_auth_sessions.py     tests/test_sec_authz_idor.py      tests/test_sec_files_and_exposure.py
tests/test_sec_infra.py             tests/test_sec_ratelimits.py
```
plus `docs/security/*` (these reports).

## Modified (26)
| File | What changed |
|---|---|
| `requirements.txt` | Flask>=3.1.3, Werkzeug>=3.1.9, reportlab>=5.0.1, python-dotenv>=1.2.4, requests>=2.33, **argon2-cffi** and (final audit) **cryptography** added |
| `.env.example`, `.gitignore` | documented security settings; ignore `logs/`, `*.log`, `*.enc` |
| `app.py` | dev server binds 127.0.0.1 (`HOST` overrides) |
| `backend/bootstrap.py` | installs hardening hooks, runs startup checks, imports the Security page |
| `backend/core.py` | proxy hops configurable, `SECRET_KEY_FALLBACKS`, form limits, 64-bit `int` converter, `sid` converter |
| `backend/db/migrations.py` | registers migration 029 |
| `backend/middleware/auth.py` | session stamps (`iat`, browser family) |
| `backend/middleware/errors.py` | generic handlers 400/403/405/429/any exception, JSON 413 for APIs |
| `backend/middleware/security.py` | CSRF failure events/strikes, extra headers, configurable HSTS, upgrade-insecure-requests |
| `backend/routes/web/auth.py` | lockouts, dummy hash, Argon2id + rehash, suspicious-login events, registration hold, teacher login hardening, impersonation exit session |
| `backend/routes/web/settings.py` | password change: verifier/hasher, attempt limit, events |
| `backend/routes/teacher/students.py` | central hasher, safe IP, revocable impersonation session |
| `backend/routes/web/doubts.py` | signed ids for student doubt URLs, escaped `LIKE` |
| `backend/routes/web/public.py` | contact form limits |
| `backend/routes/web/student.py` | stored note name re-checked before download |
| `backend/services/teacher_auth_service.py` | hash support, cached credential reader, session fingerprint |
| `backend/services/note_storage.py`, `chat_files.py` | strict PDF signature, stricter path helper |
| `backend/services/image_store.py` | docstring credential-shaped values -> placeholders |
| `README.md` | one line pointing to `docs/security/` |
| `templates/base.html` | "Security" link in the teacher menu |
| `tests/test_backend.py`, `test_profile_stage1.py`, `test_settings_stage3.py`, `test_security_stage7.py` | disclosed in report 2 |

Final audit: `backend/security/passwords.py` (rehash default 0, opt-in), `.env.example` (comment), `requirements.txt` (cryptography), `tests/test_sec_auth_sessions.py` (default no-rehash + opt-in rehash). No file removed.

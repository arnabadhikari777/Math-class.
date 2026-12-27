# 0. Final acceptance & comparison report - Math Class security completion

Baseline = the production Math Class ZIP (`Math-class_-main__2_.zip`). Result = this ZIP. Date of audit: 26 Dec 2026.
Labels: **[OK]** implemented and verified (executed here) | **[UNVERIFIED]** implemented, not verified | **[NONE]** not implemented | **[MANUAL]** needs manual configuration.

## Verdict
**Ready to deploy after the documented backup, with conditions** - not "100% secure" and not verified on a real PythonAnywhere account. No critical authentication/authorization defect was found in the final audit; the existing test suite (819 pass) and independent probes passed. Conditions: follow guide 05 (backup first, same SECRET_KEY, STRICT_STARTUP off at first), and do the manual items in section 9. One pre-existing front-end test failure (R20) is unrelated to this work.

## 1. Files changed (26 modified vs. production)
`.env.example .gitignore README.md app.py requirements.txt templates/base.html` ·
`backend/bootstrap.py backend/core.py backend/db/migrations.py backend/middleware/{auth,errors,security}.py backend/routes/teacher/students.py backend/routes/web/{auth,doubts,public,settings,student}.py backend/services/{chat_files,image_store,note_storage,teacher_auth_service}.py` ·
tests: `tests/test_backend.py test_profile_stage1.py test_security_stage7.py test_settings_stage3.py` (assertions adapted for Argon2id / migration 029, disclosed in report 2).
## 2. Files added
`backend/security/*` (passwords, redaction, events, throttle, hardening, startup, idcodec, backup) · `backend/db/m029_security_events.py` · `backend/routes/teacher/security_center.py` · `templates/teacher/security.html` · `scripts/{make_teacher_hash,scan_secrets,secure_backup,secure_restore,security_preflight}.py` · `.github/workflows/security.yml` · `SECURITY_ACCEPTED_VULNS.txt` · `tests/security_sql_review.json` · `tests/test_sec_{auth_sessions,authz_idor,files_and_exposure,infra,ratelimits}.py` · `docs/security/*`.
## 3. Files removed
None.
## 4. HQM and Chat Status Engine
`diff -r` of `hybrid-question-maker/` and `chat-status-engine/` against the production ZIP: **identical** **[OK]**. Main-app code that talks to them (routes/services) is unchanged except the shared hooks (CSRF/headers/auth). Real communication with Render/Vercel/MongoDB **[UNVERIFIED]** (their own test files pass offline/mocked).
## 5. Database
One new migration, `029_security_events`: creates table `security_events` + 2 indexes, nothing else; idempotent (`IF NOT EXISTS`, 2nd start applies nothing); `down` drops only that table. Executed on a database created and seeded by the production code: all other tables identical before/after, rollback of 029 leaves `students` untouched **[OK]**. No destructive operation is run automatically. Migrations write an automatic backup before running (existing behaviour).
## 6. Environment variables
**No existing variable removed, renamed or re-defaulted.** New (all optional, safe defaults): `ALLOWED_HOSTS` (empty = no check), `BACKUP_ENCRYPTION_KEY` (empty = plain backups), `TRUSTED_PROXY_COUNT` (1), `OPAQUE_IDS_ACCEPT_LEGACY` (1), `PASSWORD_REHASH_ON_LOGIN` (**0**; changed in the final audit from 1 so existing hashes stay roll-back-safe), `PASSWORD_HASHER` (argon2id), `TEACHER_PASSWORD_HASH` (empty, plain `TEACHER_PASSWORD` still works), `STRICT_STARTUP` (**0**), `SECRET_KEY_FALLBACKS`, `TRUSTED_ORIGINS`, `SESSION_BIND_BROWSER`, `STUDENT_SESSION_MAX_HOURS`, `TEACHER_SESSION_MAX_HOURS`, `LOGIN_MAX_FAILURES_ACCOUNT/_IP`, `LOGIN_LOCKOUT_MINUTES`, `TEACHER_LOGIN_MAX_FAILURES`, `IP_BLOCK_*`, `HSTS_*`, `SECURITY_*` (log dir/size/backups/retention/alerts). `FORCE_HTTPS` and `FLASK_DEBUG` keep their old meaning (debug on a hosted server is refused). New package: `argon2-cffi`, `cryptography` (explicit; was transitive).
**[MANUAL] before go-live:** keep/copy `SECRET_KEY` (see guide 5.9), set `ALLOWED_HOSTS`, `FORCE_HTTPS=1`, `TEACHER_PASSWORD_HASH` (optional but advised), `BACKUP_ENCRYPTION_KEY` (and store it safely - **losing it makes every encrypted backup unreadable**). Verified behaviours of all ten named variables: see test report 3.6 item 5.
## 7. Security features
| Layer | Feature | Status |
|---|---|---|
| 1 | Argon2id for new passwords; old hashes verify; opt-in rehash; lockouts per account/IP/teacher; no user enumeration; session fixation fix, absolute session age, logout kills stolen cookie, password change ends other sessions | [OK] |
| 2 | Authorization matrix over all 214 routes (anon/student/teacher), IDOR tests student-vs-student, signed opaque ids as extra layer, 405 on unsupported methods, 64-bit id guard | [OK] |
| 3 | Parameterised SQL + guard test over dynamic SQL, escaped LIKE, backup/restore with integrity check and manifest, file permissions | [OK] |
| 4 | CSRF + Origin check, CSP with nonce, X-Frame-Options, nosniff, referrer/permissions policies, HSTS when HTTPS forced, generic error pages | [OK] (headers read, **not** judged in a real browser: [UNVERIFIED]) |
| 5 | Teacher/Student only; forged role/class/id fields ignored; impersonation read-only | [OK] |
| 6 | Upload signature/extension/size checks, random names, attachment+nosniff, member-only downloads, traversal names | [OK] |
| 7 | Secret scan, preflight, startup validation, log redaction, `.gitignore` | [OK] |
| 8 | `security_events` + rotating log, suspicious-activity detection, temporary IP block, optional alert e-mail | [OK] (real SMTP [UNVERIFIED]) |
| 9 | Proxy hops, host check, cookie flags, debug guard, encrypted backups, restore, rollback guide | [OK] on code level; **real PythonAnywhere run [UNVERIFIED]** |
| 10 | 82 new tests + CI workflow + pip-audit (re-run in the final audit); bandit result is from the earlier run (3.3), not re-run | [OK]; CI workflow itself never ran on GitHub [UNVERIFIED] |
| - | Admin role, MFA/2FA, WAF, off-site backups | [NONE] (out of scope / not possible on free hosting) |
## 8. Tests actually executed
See `03_SECURITY_TEST_REPORT.md` section 3.5/3.6. Summary: compile OK; **819 passed, 1 failed (pre-existing in production ZIP too), 1 skipped**; Playwright layout tests **NOT VERIFIED**; pip-audit 1 accepted (Pillow, no fix exists); preflight 0 FAIL; secret scan clean; migration/backup/startup/route probes executed.
Functional regression (registration/login, dashboards, tests & attempts, results, doubts, AI assistant, chat + attachments, announcements, push, uploads/media) is covered by the pre-existing 737 tests, which still pass unchanged apart from the disclosed adaptations; live third-party services (Gemini/OpenAI, Cloudinary, SMTP, Web Push, HQM, Chat Status Engine) were mocked: **[UNVERIFIED] live**.
## 9. Remaining risks
`06_UNRESOLVED_RISKS.md` (R1-R24). Most relevant: no real-browser CSP check, no live-service test, Pillow CVE without fix, rollback after users set new (Argon2id) passwords needs "Forgot password" or a DB restore, flaky-run note in test report 3.5.
## 10. Deployment steps (PythonAnywhere) and 11. Rollback steps
Exact steps: `05_DEPLOYMENT_AND_ROLLBACK_GUIDE.md` (sections 5.1-5.9). Short form: backup (`python scripts/secure_backup.py`, copy `uploads/` and `.env`) -> upload ZIP into a NEW folder, keep the old folder -> virtualenv `pip install -r requirements.txt` -> copy `.env` + `.secret_key` + `database.db` + `uploads/` from the old folder -> `python scripts/security_preflight.py` -> point WSGI to the new folder -> Reload -> smoke test (student login, teacher login, test attempt, chat file, doubt). Rollback: point WSGI back to the old folder and Reload (migration 029's extra table is ignored by old code); restore the DB backup only if users already got Argon2id hashes.

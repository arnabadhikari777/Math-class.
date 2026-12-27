# 6. Unresolved risks and limits - this application is NOT "100% secure"

| # | Risk | Why it remains / what to do |
|---|---|---|
| R1 | **Hybrid Question Maker backend still pins Flask/Werkzeug 3.0.3, python-dotenv 1.0.1** (`hybrid-question-maker/backend/requirements.txt`) and its internals, and the Chat Status Engine (Go/Rust), were **not audited** | Instruction was not to touch them. Audit and bump them separately (known advisories for those versions are listed in report 1, F1) |
| R2 | The browser stores a **signed (not encrypted) session cookie**; whoever copies it can use the session until logout/expiry. Browser-family binding is weak (a thief can copy the User-Agent) | Revocation, age limits, session_version, HttpOnly/Secure/SameSite reduce it; server-side sessions or device binding would need a larger redesign |
| R3 | **Pictures (doubts, chat, profile) are public Cloudinary URLs** - anyone who has the URL can open the image; app-side authorisation cannot protect it | Needs Cloudinary "authenticated"/signed delivery - a media migration, not done (instruction: do not migrate existing files) |
| R4 | CSP still allows `style-src 'unsafe-inline'` (the front end uses inline styles) | Removing it would break the UI; scripts are strict (nonce, no inline handlers, no eval) |
| R5 | No multi-factor authentication for the teacher; teacher password is one secret in `.env` | Use a long unique password/hash; MFA not implemented |
| R6 | Lockouts are temporary and per account: an attacker can annoy a student (15 min) by guessing wrong passwords; the teacher lock can likewise be triggered by guessing the username | Reset by e-mail clears a student lock; thresholds are configurable; teacher is told in events |
| R7 | IP-based blocking/limits can hit many students behind one school/mobile-carrier address | Thresholds high by default; tune `IP_BLOCK_STRIKES` |
| R8 | Contact form posts directly to the external Email Sender service (`form-action` in CSP) - its CSRF/rate-limit protection is outside this project | Review that service separately |
| R9 | Server-level attacks (request smuggling at nginx, DDoS, TLS settings) are handled by PythonAnywhere, not by this code; app-level guards are best-effort | - |
| R10 | Argon2id rollback caveat (see guide 5.4); Argon2 timing on the free CPU not measured | Default is now `PASSWORD_REHASH_ON_LOGIN=0`; switch to 1 only when rollback is no longer wanted |
| R11 | Pillow CVE-2026-137940 (transitive, unreachable) accepted; future advisories need the CI/`--audit` run | `SECURITY_ACCEPTED_VULNS.txt` |
| R12 | Security events live in the same SQLite file as the data (an attacker with DB write access can erase them); alert e-mail depends on working SMTP | Ship `logs/security.log` off-box if needed |
| R13 | Not tested in a real browser, on a real PythonAnywhere account, or by an independent penetration tester | Do a manual smoke test after deploy (login, test, chat file, doubt, PDF, Teacher > Security) |
| R14 | Original ZIP / git history still contain the old docstring values (F2) | Rotate Cloudinary credentials if they were real |
| R15 | `m027_teacher_chat` not in the migration list (pre-existing quirk) | Left unchanged |


## Added in the final audit
| ID | Risk / limitation | Status |
|---|---|---|
| R20 | `tests/test_chat_stage5.py::test_70_chat_screen_in_jsdom` (reply-quote in jsdom) **fails in the ORIGINAL project too**; `static/js/chat.js` is unchanged by this upgrade. Not security related, not fixed (outside scope: chat front-end). | Pre-existing, open |
| R21 | `tests/hqg_grouping_test.js` (standalone script, not part of pytest) fails in the original too; it tests HQG front-end grouping. | Pre-existing, open |
| R22 | `tests/test_mobile_layout_stage6.py` needs Playwright + Chromium; the browser could not be downloaded in the audit environment: **NOT VERIFIED**. CSP/headers never exercised in a real browser. | Open (run once on a PC) |
| R23 | Pillow 13.0.0: `pip-audit` still reports CVE-2026-137940 with no fixed version (re-confirmed in the final audit). Accepted in `SECURITY_ACCEPTED_VULNS.txt`; uploads are checked before Pillow touches them. Re-run `pip-audit` regularly. | Accepted |
| R24 | Nothing was tested against real PythonAnywhere, SMTP, Cloudinary, Gemini/OpenAI, Web Push, MongoDB/Render/Vercel (HQM, Chat Status Engine). Integration was only checked at code level (their files are byte-identical to the original). | NOT VERIFIED |

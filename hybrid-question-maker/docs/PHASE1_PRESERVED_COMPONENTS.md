> **HISTORICAL RECORD (Phase 1).** Some statements below were true for Phase 1 only (Gemini was only loaded and never called; a database name had to start with `hybrid`; `HYBRID_DB_ALLOW_NONEMPTY`). They are superseded by `PHASE2_1_ARCHITECTURE.md`, `PHASE2_1_PROVIDER_CONFIGURATION.md` and the current `.env.example`.

# PHASE 1 - Preserved components

What had to stay, where it lives now, and how it was verified.

## A. Math Class (PythonAnywhere) - unchanged

| Component | Status | Evidence |
|---|---|---|
| All Math Class files outside `hybrid-question-maker/` | **221 of 224 byte-identical** | `tests/verify_math_class_unchanged.py` compares SHA-256 against the original ZIP |
| The 3 that differ | `render.yaml` (rewritten, see D), `HYBRID_PHASE3_FIX_DEPLOYMENT_BN.md`, `HYBRID_PHASE4_DEPLOYMENT_BN.md` (deleted: guides for the cancelled architecture) | listed in `PHASE1_DELETED_FILES.md` |
| Teacher login, `/teacher/hybrid/launch`, `/teacher/hybrid/launch-token`, `/teacher/hybrid/bank`, import and image routes, `backend/services/hybrid_sso.py`, `static/js/hybrid_bank.js` | **Not modified** | same comparison |
| Math Class's own HQM test (`tests.test_hybrid`, 14 tests) | Passes on the original and on the result | see note on the missing fixture in `PHASE1_REPORT.md` |
| No Admin account or dashboard was introduced | confirmed | the API has no roles; `principal` = teacher id |

## B. Teacher authentication and single sign-on - same contract

| Contract element | Preserved value |
|---|---|
| Entry | Math Class redirects to `<HYBRID_FRONTEND_URL>/#launch=<token>&back=<math class bank url>` |
| Token | HS256 JWT-style, `iss=math-class`, `aud=hybrid-question-maker`, `typ=launch`, 60 s, single-use `jti` |
| Secret | `HYBRID_SSO_SECRET` (32+ characters) - the **same value** on Math Class and on the API; issuer/audience via `HYBRID_SSO_ISSUER` / `HYBRID_SSO_AUDIENCE` |
| Exchange | `POST /api/v1/auth/sso/exchange` → session token (issuer `hybrid-question-maker`, audience `hybrid-api`), refresh and `me` unchanged |
| Code | `internal/auth/token.go` is the **same file** as before, with its original unit tests |
| Single use | nonce stored in `hqm_sso_nonces` (survives restarts; verified) |

Verified with tokens minted by **Math Class's own signer** (`backend/services/hybrid_sso.make_launch_token`, unmodified): accepted by the Go
backend in the Node integration test and in `tests/legacy_database_compat.py` (both call the real signer), second use refused. The Go unit/API tests use the
Go implementation of the same token format.

## C. MongoDB

See `PHASE1_DATABASE_REPORT.md`: same connection variables, same database name rule, same collections, same indexes, no data touched.

## D. Hosting / Render

| Item | Preserved | Changed |
|---|---|---|
| Services | `hybrid-question-maker-api` (Docker web) and `hybrid-question-maker-web` (static) - same names, so Render updates the existing services | The image now contains the Go backend + four engines; the static site is plain JavaScript |
| Health path | `/api/v1/health` | readiness added at `/api/v1/health/ready` |
| Variables | `HYBRID_MONGODB_URI`, `HYBRID_DATABASE_NAME`, `HYBRID_SECRET_KEY`, `INTERNAL_API_SECRET`, `HYBRID_SSO_*`, `HYBRID_ALLOWED_ORIGINS`, `GEMINI_API_KEY_1..3`, `AI_GEMINI_*`, `AI_MAX_OUTPUT_TOKENS`, `VITE_API_BASE_URL`, `VITE_MATH_CLASS_URL` | New: `HYBRID_FRONTEND_URL` on the API (same name/value as in Math Class's `.env`). Obsolete and removed from the Blueprint: upload limits, job/worker settings, OCR/PDF/AI-provider routing |
| Configuration files | **One** authoritative `/render.yaml` | The duplicate `hybrid-question-maker/deployment/render.yaml` and `render.flask-legacy.yaml` were removed |
| Math Class hosting | PythonAnywhere, untouched | - |

## E. Gemini connection

Preserved: variable names and the values already in `render.yaml` (`GEMINI_API_KEY_1..3` stay in the dashboard, `AI_GEMINI_DEFAULT_MODEL=gemini-3.5-flash-lite`,
`AI_GEMINI_THINKING_LEVEL=minimal`, `AI_GEMINI_STRUCTURED=1`, `AI_MAX_OUTPUT_TOKENS=8192`). Go validates them at start-up; only the Python engine receives them
(environment allow-list); it counts the keys and validates the other values. **No Gemini request is made** (the Python engine contains no HTTP client; a test enforces it).
Not carried over (belong to the removed pipeline, will be re-decided in Phase 2): `AI_PROVIDER`, `AI_FALLBACK_PROVIDERS`, OpenAI/Anthropic/compat/local provider settings, chunk and page-worker settings.
The old Gemini provider code and key-rotation code are removed; Phase 2 rebuilds them inside the Python engine under Go's control (the original ZIP keeps the old code for reference).

## F. Question Bank (needed by the Math Class bank page)

Endpoints `/questions…` and `/question-sets…` are preserved with the same paths, bodies, status codes and ownership rules, tested by replaying what `hybrid_bank.js`
does (`bank_compat_test.go`). The validator behind teacher edits was ported from Python to Go and is checked against 51 vectors produced by the original Python.

## G. Reusable security code

Kept: launch/session token code and tests, single-use nonce store, constant-time comparison, rate limiter, CORS allow-list, response headers, request-id handling,
secret redaction in errors, database-name guard, production-only strictness of configuration (placeholders in the MongoDB URI rejected, memory store and disabled
auth refused in production).

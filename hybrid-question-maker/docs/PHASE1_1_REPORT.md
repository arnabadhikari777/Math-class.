# PHASE 1.1 — Foundation Compatibility & Bug Fixes Report

**Date:** 2026-12-11  
**Scope:** Corrective phase only. No new features. No Phase 2 work.

## Objective

Make Hybrid Question Maker safe to use on an **existing MongoDB Atlas database that is shared with other applications**, while leaving Math Class and the Phase 1 architecture unchanged.

## Bugs fixed

1. **Artificial database-name prefix**  
   Previously, `HYBRID_DATABASE_NAME` had to match `^hybrid[A-Za-z0-9_-]{0,50}$`.  
   **Fixed:** validation uses legitimate MongoDB naming rules (1–63 characters; letters, digits, `_`, `+`, `-`). Any valid name is accepted.

2. **SafeInit refused foreign collections**  
   Previously, if the database contained non-`hqm_*` collections and `hqm_meta` was missing, startup failed unless `HYBRID_DB_ALLOW_NONEMPTY=1`.  
   **Fixed:** `SafeInit` only examines and creates HQM-owned collections. Foreign collections never block startup. The override is no longer required (kept as a deprecated, no-op flag for existing deployments).

3. **Inventory inspected foreign collections**  
   Previously, document counts and indexes were read for every collection.  
   **Fixed:** foreign collections are reported by name only (metadata); document counts and indexes are read only for `hqm_*` collections.

4. **Render Blueprint hard-coded a database name**  
   Previously, `render.yaml` set `HYBRID_DATABASE_NAME: hybrid_question_maker`.  
   **Fixed:** the variable is now `sync: false` so the existing dashboard value is preserved and the operator can set the real Atlas database name without Blueprint overwrite.

## Files changed

| Path | Change |
|------|--------|
| `backend/go-orchestrator/internal/database/mongo.go` | Name validation, SafeInit shared-DB behaviour, Inventory metadata-only for foreign collections |
| `backend/go-orchestrator/internal/config/config.go` | Name validation rules; deprecation warning for `HYBRID_DB_ALLOW_NONEMPTY` |
| `render.yaml` | `HYBRID_DATABASE_NAME` → `sync: false` with documentation comments |
| `backend/go-orchestrator/tests/config_test.go` | Accept shared names; reject invalid characters; deprecation test |
| `backend/go-orchestrator/tests/mongo_integration_test.go` | Shared-DB acceptance, non-hybrid name, invalid-name rejection, foreign-data preservation |
| `docs/PHASE1_1_*.md` | New Phase 1.1 documentation (this set) |
| `docs/PHASE1_ENV_SETUP_BN.md` | Notes on shared DB and `HYBRID_DATABASE_NAME` |
| `docs/PHASE1_DEPLOYMENT_BN.md` | Notes on shared DB and Render dashboard |

## Components preserved (unchanged)

- All HQM collection names: `hqm_meta`, `hqm_sso_nonces`, `hqm_question_sets`, `hqm_questions`, `hqm_jobs`
- Existing HQM indexes and documents
- Math Class (SQLite, login, exam, notification, question bank)
- Teacher SSO token format, issuer, audience, secret, replay protection
- Language responsibilities (Go orchestrator, Python/Rust/C++/Java engines, plain JS frontend)
- Engine discovery, contracts, scheduler, question-bank API surface
- Security: no logging of MongoDB URIs, secrets, or Gemini keys

## Math Class integration summary

- Math Class uses **SQLite only** (`database.db`). It has **no MongoDB connection**.
- HQM communicates with Math Class via **SSO launch tokens** (shared `HYBRID_SSO_SECRET`) and HTTP API URLs.
- No Math Class files were modified in Phase 1.1.
- Direct Math Class → Atlas integration does **not** exist and is left as an outstanding decision (not in scope).

## Tests

See `PHASE1_1_TEST_RESULTS.md`.

## Remaining limitations

- Integration tests that need a live MongoDB require `HQM_TEST_MONGODB_URI` and were not run against production.
- Math Class remains on SQLite; any future shared-question-bank design is out of Phase 1.1 scope.
- `HYBRID_DB_ALLOW_NONEMPTY` is deprecated but still parsed for compatibility.

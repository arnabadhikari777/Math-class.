# PHASE 1.1 — Math Class Integration (Inspection Report)

**Inspection method:** direct reading of Math Class source under the repository root (not assumptions from old reports).

## 1. Which database Math Class uses

**SQLite only.**

- File: `<project>/database.db`
- Connection helpers: `backend/db/connection.py`
- Schema / migrations: `backend/db/schema.py`, `backend/db/migrations.py`, and numbered migration modules
- No ORM; raw `sqlite3`

## 2. MongoDB in Math Class

**Math Class has no MongoDB connection implementation.**

- No `pymongo` in `requirements.txt`
- No MongoDB URI or client code in Math Class Python packages
- `tests/test_hybrid.py` explicitly states: Math Class never connects to MongoDB

## 3. Question bank storage

- Math Class’s own question bank lives in **SQLite** (migration `007_question_bank` and related tables).
- HQM’s question bank lives in **MongoDB** collections `hqm_questions` / `hqm_question_sets`.
- The two are separate. Phase 1.1 does **not** migrate or merge them.

## 4. How HQM communicates with Math Class

1. **Teacher SSO (launch token)**  
   Math Class signs a short-lived JWT with `HYBRID_SSO_SECRET` (issuer `math-class`, audience `hybrid-question-maker`).  
   The teacher’s browser opens the HQM frontend with that token; HQM exchanges it once for a session.

2. **HTTP URLs**  
   Math Class is configured with `HYBRID_FRONTEND_URL` / `HYBRID_API_URL` (environment on PythonAnywhere).  
   HQM allows the Math Class origin via `HYBRID_ALLOWED_ORIGINS`.

No shared database protocol is used between the two applications.

## 5. Teacher SSO dependencies

SSO depends on:

- Shared secret `HYBRID_SSO_SECRET` (same value in Math Class `.env` and HQM Render env)
- Issuer / audience defaults (`math-class` / `hybrid-question-maker`)
- Replay protection via `hqm_sso_nonces` in MongoDB (HQM side only)
- Teacher identity mapping from the token `sub` claim

None of this requires Math Class to talk to MongoDB.

## 6. Safety rules applied in Phase 1.1

- Math Class source was **not modified**.
- SQLite was **not** replaced or migrated.
- Login, exam, notification, and Math Class question-bank systems are untouched.
- Hosting (PythonAnywhere for Math Class, Render for HQM) is unchanged.

## 7. Outstanding integration decision

Direct Math Class → Atlas integration (e.g. reading HQM questions from MongoDB inside Math Class) **does not exist** and is **not** introduced in Phase 1.1. It remains a future architectural decision outside this corrective phase.

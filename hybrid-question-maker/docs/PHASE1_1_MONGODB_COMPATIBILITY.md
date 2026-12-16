# PHASE 1.1 — MongoDB Shared-Database Compatibility

## Problem (Phase 1)

The Go orchestrator required:

1. Database names starting with `hybrid`.
2. Refusal to initialise when non-`hqm_*` collections existed (unless `HYBRID_DB_ALLOW_NONEMPTY=1`).

This blocked using a real shared Atlas database that already holds other applications' collections.

## Required behaviour (Phase 1.1)

- HQM and other apps may use the **same** MongoDB database.
- HQM uses **only** its own collections (namespaced with `hqm_`).
- Other applications' collections may exist and **must never** block HQM startup.
- HQM must never modify, delete, or drop foreign collections or their data.
- Collection names are **not** renamed.

## Owned collections (unchanged)

| Collection | Purpose |
|------------|---------|
| `hqm_meta` | Schema marker (`_id: "schema"`, `schema_version: 1`) |
| `hqm_sso_nonces` | Single-use SSO nonce store (TTL) |
| `hqm_question_sets` | Question set metadata |
| `hqm_questions` | Question bank documents |
| `hqm_jobs` | Legacy pipeline jobs — **never created or modified** by Phase 1/1.1 |

## Configuration

| Variable | Role |
|----------|------|
| `HYBRID_MONGODB_URI` | Existing Atlas connection string (never in Git; never logged) |
| `HYBRID_DATABASE_NAME` | **Actual** database name on the cluster (any valid MongoDB name) |
| `HYBRID_DB_ALLOW_NONEMPTY` | **Deprecated.** Shared DBs are always accepted. Setting `=1` only emits a warning. |

### Valid database name rules

- 1–63 characters
- Letters, digits, underscore, plus, hyphen
- Not empty, not starting with `system.`
- No `/ \ . " $` or whitespace

Examples that are now valid: `production`, `mathclass_shared`, `app_db`, `hybrid_question_maker`.

## SafeInit behaviour

1. Lists collection names.
2. Creates missing members of `OwnedCollections` only.
3. Upserts the `hqm_meta` schema marker (idempotent).
4. Ignores foreign collections completely.
5. Does not drop, recreate, or alter indexes of existing HQM collections.
6. Does not touch `hqm_jobs`.

## Inventory behaviour

- HQM-owned collections: estimated document counts + index names.
- Foreign collections: **name only** (no document inspection, no index listing).

## Safety guarantees

- No `Drop` / `DropDatabase` / `DropIndexes` in production code paths.
- Connection strings and credentials are sanitised from error messages.
- Foreign data is never written or deleted by HQM.

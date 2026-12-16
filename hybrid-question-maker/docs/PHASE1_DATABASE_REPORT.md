> **HISTORICAL RECORD (Phase 1).** Some statements below were true for Phase 1 only (Gemini was only loaded and never called; a database name had to start with `hybrid`; `HYBRID_DB_ALLOW_NONEMPTY`). They are superseded by `PHASE2_1_ARCHITECTURE.md`, `PHASE2_1_PROVIDER_CONFIGURATION.md` and the current `.env.example`.

# PHASE 1 - Database report

Scope: the MongoDB Atlas database used by Hybrid Question Maker. Math Class itself uses SQLite on PythonAnywhere and **never
connects to MongoDB**, so the Math Class database is not involved and was not touched.

## 1. Existing connection (preserved)

| Item | Value | Where |
|---|---|---|
| Connection string variable | `HYBRID_MONGODB_URI` | Render dashboard (`sync: false`, never in Git). Unchanged name. |
| Database name variable | `HYBRID_DATABASE_NAME` | Render. The Blueprint (`/render.yaml`) carries `hybrid_question_maker` - the name the project already used. |
| Name rule | any valid MongoDB name (Phase 1.1: no hybrid prefix required) | Phase 1.1 removed the hybrid-prefix rule. Shared databases are supported; HQM only uses hqm_* collections. |
| Other settings | `HYBRID_MONGO_TIMEOUT_MS` (5000), `HYBRID_DB_ALLOW_NONEMPTY` (off) | Unchanged meaning. |

**What this report cannot know:** the value of `HYBRID_MONGODB_URI` and the *live* database name are set in your Render dashboard
and were never in the upload. The code does not guess or replace them. After deployment, `GET /api/v1/system/status`
(or the dashboard's **Database** card) shows the database name the backend actually connected to and every collection it found -
compare it with Atlas. If the name differs from `hybrid_question_maker`, set `HYBRID_DATABASE_NAME` to your real name in Render.

## 2. Collections and ownership

All HQM collections start with `hqm_`. "Owner" = which code reads/writes them.

| Collection | Content | Phase 1 code | Status |
|---|---|---|---|
| `hqm_questions` | Question Bank records (one per MCQ) | Go `questionbank` (read/edit/delete by the teacher, manual add) | **Reused unchanged** |
| `hqm_question_sets` | Groups of questions | Go `questionbank` | **Reused unchanged** |
| `hqm_sso_nonces` | Used launch-token ids (TTL: auto-removed after expiry) | Go `database` | **Reused unchanged** |
| `hqm_meta` | One bookkeeping document `_id: "schema"` (`schema_version: 1`) | Go `database.SafeInit` (upsert of `last_checked_at`) | **Reused unchanged** |
| `hqm_jobs` | Job records of the cancelled upload/OCR/AI pipeline | **none** | **Left untouched.** Not read, written, created or dropped. Existing records stay. |

Every question/set document is scoped by `owner` (the teacher id from Math Class sign-in).

## 3. Indexes (all pre-existing; recreated only if missing, with identical definitions)

Captured from a database initialised by the **previous** backend:

| Collection | Index | Keys | Options |
|---|---|---|---|
| `hqm_questions` | `owner_1_content_key_1` | `owner`↑, `content_key`↑ | **unique**, partial filter `content_key` is a string - the duplicate protection |
| `hqm_questions` | `owner_1_set_id_1_created_at_-1` | `owner`↑, `set_id`↑, `created_at`↓ | |
| `hqm_questions` | `owner_1_validation_status_1` | `owner`↑, `validation_status`↑ | |
| `hqm_questions` | `owner_1_requires_image_1` | `owner`↑, `requires_image`↑ | |
| `hqm_questions` | `owner_1_topic_1` | `owner`↑, `topic`↑ | |
| `hqm_question_sets` | `owner_1_created_at_-1` | `owner`↑, `created_at`↓ | |
| `hqm_question_sets` | `job_id_1` | `job_id`↑ | |
| `hqm_sso_nonces` | `expires_at_1` | `expires_at`↑ | TTL `expireAfterSeconds: 0` |
| `hqm_jobs` | `owner_1_created_at_-1`, `status_1_updated_at_1` | | legacy; kept in the database, no longer managed |

All indexes are still relevant to the Question Bank, except the two `hqm_jobs` indexes (harmless, kept).
The `job_id` index on `hqm_question_sets` and the `job_id` field on questions stay because existing documents carry them.

## 4. What the new Go database layer does (and never does)

- `database.Connect` - validates the name rule, connects with the existing URI, pings. Errors never contain the connection string.
- `database.SafeInit` - creates **only missing** collections among the four owned ones, upserts the `hqm_meta` schema document. Refuses a database that
  holds other applications' collections (unless `HYBRID_DB_ALLOW_NONEMPTY=1`). Idempotent.
- `database.Inventory` - **read-only**: collection names, document counts (estimated), index names, schema version.
- `questionbank.NewMongo` / `database.NewMongoNonces` - `CreateOne` for each index above (a no-op when the identical index exists).
- **Never:** `Drop`, `DropDatabase`, `DropIndexes`, `RenameCollection`, `$out`, `$merge`; `DeleteMany` exists only inside the question bank
  for the teacher's own explicit "delete selected questions" and is always scoped by owner and ids. A test scans the source for this.
- The future question-generation schema is **not** implemented; nothing was added to the documents.

## 5. Reuse and future migration

| Structure | Decision |
|---|---|
| `hqm_questions`, `hqm_question_sets`, `hqm_sso_nonces`, `hqm_meta` | Reused as they are. |
| `hqm_jobs` | Obsolete for the new architecture. Keep the data; a later phase may archive/export and then drop it **only on an explicit request**. No destructive migration is needed or run. |
| Question fields describing the old pipeline (`job_id`, `ocr_confidence`, `chunk_index`, `extraction_method`, `source_*`, `answer_source` ...) | Kept: they are in existing documents and the Math Class bank page displays some of them. A later phase can add new fields (additive, versioned through `hqm_meta.schema_version`) for the new generation/verification workflow. |
| Phase 2+ generation records, verification results | **To be designed** in their phases (new collections, additive, `hqm_` prefix, with the same non-destructive initialisation). Not created now. |

## 6. Evidence (actually executed)

- `tests/legacy_database_compat.py`: the **original** Go backend (from the upload) initialised a database; the **new** backend was started on it in production
  mode, signed in a teacher with a Math Class token, listed and edited the old questions, and kept the old used-token invalid. Compared before/after:
  **15 indexes and 7 documents, nothing lost or changed**; no collection added (all owned ones already existed).
- `go test ./tests` against a real `mongod` 7.0.34: database name and collections detected correctly (including counts, owned flag and index names);
  `SafeInit` run three times changes nothing; `hqm_jobs` is not created on a fresh database and untouched on an existing one; a database containing a foreign
  collection is refused and the foreign data untouched; connection errors never contain the password.
- **Not tested:** MongoDB Atlas itself (SRV URI, TLS, cluster permissions). The tests ran against a local MongoDB 7.0.34 server.
  Atlas needs the database user to have *readWrite* on the HQM database (and permission to create collections/indexes on first start).

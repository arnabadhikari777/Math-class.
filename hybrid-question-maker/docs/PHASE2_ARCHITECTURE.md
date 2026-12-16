# Phase 2 – Architecture

Phase 2 turns the Phase 1.1 foundation into a working question workflow. **Go is the only coordinator**; Python, Rust, C++ and Java never start work for each other and never call each other. Every message between components is a JSON document that follows a schema in `shared/contracts/schemas/`.

```
Teacher (browser: HTML + CSS + JavaScript)
        │  HTTPS + session token (Math Class SSO, unchanged)
        ▼
Go orchestrator  ── validates selections, resolves category ids, builds the AI instruction, runs the job, saves everything
   │      │             │
   │      │             └─ MongoDB (existing database, HQM-owned hqm_* collections only)
   │      │
   │      ├─ question.generate ─▶ Python Gemini engine ─▶ Google Gemini (one question per request, key fallback)
   │      │
   │      ├─ answer.verify ──────▶ Rust engine  ┐  the SAME parameters, sent to each engine separately;
   │      └─ answer.verify ──────▶ C++ engine   ┘  Go collects both answers and decides the final status
   └─ Java engine: unchanged (export utility; not needed by Phase 2, deliberately not wired in)
```

## The workflow (`internal/generation`)

1. **Validate** – class, subject, chapter, difficulty 1-10, count 1-30. All problems are reported together; nothing starts if anything is wrong. The chain must be consistent (the chapter must belong to the subject, the subject to the class, the topic to the chapter) and every category must be active.
2. **Duplicate protection** – the browser sends a `request_id`; repeating it returns the same job. A second generation while one runs for the same teacher is refused (`generation_in_progress`).
3. **Create** the Question Set (status `generating`) and the job, then run in the background.
4. **For each question** (one Gemini request per question, as planned in Phase 1):
   - Go builds the predefined instruction (`internal/genprompt`) from the validated selections and the fixed rules, and sends it to the Python engine.
   - The answer is validated against `question-generate-response.schema.json` **and** again by Go (four non-empty, different options; one correct option A-D). Nothing invalid reaches the database.
   - Go sends the identical `answer.verify` parameters to Rust and to C++ (in parallel), validates both answers against `answer-verify-response.schema.json`, and decides the final status (`internal/verification`).
   - The question is saved individually. A question whose normalised text already exists is **not** saved (unique index `owner + text_key`); the job counts it as a skipped duplicate and asks the model for a different one.
5. **Finish** – the job becomes `completed`, `partial`, `failed` or `cancelled`; the set gets its counters. A job that created nothing leaves no empty set behind.

Stop rules: quota exhausted on every key or no key configured ⇒ the job stops at once (partial/failed with a clear message); three consecutive failed attempts ⇒ stop; at most 4 attempts per question. A restart marks running jobs `failed` ("The server restarted…").

## Final verification status (Go decides, `internal/verification`)

| Rust | C++ | Final status |
|---|---|---|
| confirmed | confirmed | **VERIFIED** (the only way a *final verified answer* is set) |
| contradicted (either) | anything | NEEDS_REVIEW |
| confirmed | not_checkable / unavailable | NEEDS_REVIEW (engines do not agree / only one could check) |
| not_checkable | not_checkable | UNVERIFIED |
| unavailable | not_checkable | VERIFICATION_ERROR |
| unavailable | unavailable | VERIFICATION_ERROR |

A proposed answer is never "verified" because Gemini proposed it; an unavailable engine never counts as success; the proposed answer, both engines' verdicts and their evidence are stored with the question. A final answer changes only through a recorded teacher action (`answer_history`).

### What the verification engines really do

Both engines implement the **same documented specification independently** (Rust: `f64` + recursive descent; C++: `long double` + precedence climbing) and are held to `shared/contracts/verification-vectors.json` (30 cases) and to a cross-engine fuzz test (≈2,900 generated questions must give identical verdicts).

* `text_arithmetic` – the question *is* a calculation ("What is 12 × 7?", "Evaluate sqrt(144) + 3"): the engine evaluates the arithmetic written in the question itself. The AI's claim is not involved.
* `arithmetic_value` / `equation_substitution` – the question carries a machine-checkable relation (`check`) next to it; every option is evaluated/substituted and exactly one option must satisfy it. The relation's numbers must appear in the question text (a sanity check that it belongs to this question).
* Everything else (history, science facts, language, word problems without a relation) → `not_checkable` → status UNVERIFIED. The engines do **not** pretend to verify these.

**Limit, stated plainly:** VERIFIED means "two independent programs confirmed the proposed option against the calculation/equation attached to the question". It does not mean the wording of a word problem was understood. Teachers can review any question and change the key; every change is recorded.

## Contracts (all JSON, all validated)

| Contract | Direction |
|---|---|
| `question-generate-request.schema.json` | Go → Python (`question.generate`) |
| `question-generate-response.schema.json` | Python → Go |
| `answer-verify-request.schema.json` | Go → Rust, Go → C++ (`answer.verify`) |
| `answer-verify-response.schema.json` | Rust / C++ → Go |
| `verification-check.schema.json` | the optional machine-checkable relation |
| `verification-vectors.json` | shared test vectors for both verification engines |

The public `POST /api/v1/tasks` endpoint still accepts only the Phase 1 `system.*` operations; `question.generate` and `answer.verify` can be scheduled only by the orchestrator's own workflow (`Scheduler.Run`).

## Collections (all HQM-owned; legacy collections untouched)

| Collection | Content |
|---|---|
| `hqm_categories` | Class → Subject → Chapter → Topic records (stable ids) |
| `hqm_gen_questions` | one document per generated MCQ |
| `hqm_gen_sets` | Question Sets |
| `hqm_gen_jobs` | generation jobs (progress, errors) |
| `hqm_test_attempts` | test attempts and scores |

Phase 1.1 collections (`hqm_questions`, `hqm_question_sets`, `hqm_sso_nonces`, `hqm_meta`) are not modified; the Math Class "Hybrid Question Bank" page keeps working on them. Indexes are created idempotently at start-up (`NewMongo`); nothing is dropped. No API key or secret is ever stored in a question record.

## API (all except `/meta/time` require the teacher session; every record is private to its teacher)

`GET /meta/time`, `GET /meta/difficulty`
`GET|POST /categories`, `GET|PATCH|DELETE /categories/{id}` (`?confirm=true`), `POST /categories/{id}/archive|restore`, `POST /curriculum/import`
`POST /generation/jobs`, `GET /generation/jobs[/{id}]`, `POST /generation/jobs/{id}/cancel`
`GET /qsets`, `GET|PATCH|DELETE /qsets/{id}`, `POST /qsets/{id}/tests`, `GET /qsets/{id}/attempts`
`GET /generated-questions` (search), `PATCH /generated-questions/{id}/review`
`GET /tests/{id}`, `PUT /tests/{id}/answers`, `POST /tests/{id}/submit`

Unknown JSON fields are refused: a request that tries to send a `prompt` or a `question_type` gets `400`.

## Security notes

API keys exist only inside the Python engine's environment; `/system/status` and `/health` report counts, never values; the engine accepts a custom Gemini base URL only for `http://127.0.0.1` (tests), so a key can never be sent to another host. Test-mode responses are built from a separate view that contains no answer, explanation or verification data; scoring happens on the server from the stored key and the key is snapshotted into the result at submission.

## Frontend

Plain HTML/CSS/JavaScript (no framework). Pages: *Create questions*, *Question sets* (list, teacher view with answer key and review, test mode), *Find questions*, *Categories*, *System*. A page's state survives the 15-second status refresh. No inline styles or scripts (the Render Content-Security-Policy forbids them).

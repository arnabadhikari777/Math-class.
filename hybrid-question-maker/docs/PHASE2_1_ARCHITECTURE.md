# HQM Phase 2.1 — Architecture

Phase 2.1 replaces the Gemini-only question writer with a provider-independent one and hardens the surrounding system. It is an extension of the Phase 2
architecture, not a redesign: **Go stays the only coordinator**, the other engines keep their jobs, and nothing about the question contract, the
verification rules, the database layout, SSO or IST handling changed.

## 1. Responsibilities (unchanged)

```
 Browser (HTML/CSS/JS)  ──HTTPS──▶  Go orchestrator  ──JSON lines (stdin/stdout)──▶  Python AI engine     (writes ONE MCQ per request)
                                        │  (the only coordinator:                 ├─▶  Rust verification   (independent answer check)
                                        │   jobs, retries, idempotency,           ├─▶  C++ verification    (independent answer check)
                                        │   status, storage)                      └─▶  Java export
                                        ▼
                                     MongoDB (hqm_* collections only)
```
No engine ever tells another engine what to do. Python never calls Rust/C++; it returns a question to Go, and Go sends the *same* question and proposed
answer to both verification engines.

> **Naming.** The AI engine is still called `gemini-engine` (directory `engines/python/gemini-engine`, module `gemini_engine`). The name is kept
> on purpose: Render dashboards may already contain `HYBRID_REQUIRED_ENGINES=gemini-engine,…`, and renaming would break a working deployment for no
> functional gain. It now hosts every provider; `engine.json` says so.

## 2. Inside the Python AI engine

```
 question.generate  ─▶ generate.py (contract check)
                          │
                          ▼
                    manager.py  ── AI Provider Manager ───────────────────────────────────────────────────────┐
                          │  walks the configured order ONCE: default provider, then fallbacks (if enabled)    │
                          │  per provider: key pool → adapter.build() → client.post_json() → adapter.interpret()│
                          ▼                                                                                    │
            providers/{gemini,openai,groq}.py   ← one adapter each: request shape, auth header,                │
                          │                       structured-output mechanism, error/response meaning          │
                          ▼                                                                                    │
                    validation.py  ── the ONE strict MCQ validator + response normaliser ◀───────────────────────┘
                          │   (nothing a provider returns reaches Go without passing here)
                          ▼
                 normalised result  →  Go
```

| Module | Role |
|---|---|
| `endpoints.py` | The only place that decides where a key may be sent (fixed official HTTPS hosts; exact-loopback override outside production). |
| `client.py` | The only module that touches the network (`urllib`). Re-validates the final URL, **never follows redirects**, keeps only rate-limit headers. |
| `keys.py` | Per-provider key pool: any number of slots, de-duplicated, park / disable / cool-down with the *reason* remembered. |
| `config.py` | Parses and validates every setting; a wrong value is replaced by the default and reported, never fatal. |
| `providers/base.py` | The unified interface (`build`, `interpret`), outcome categories, JSON schemas, the structured-output ladder. |
| `providers/{gemini,openai,groq}.py` | Independent adapters. OpenAI and Groq share only a small chat-completions base (`providers/chat.py`); each keeps its own quota, refusal and structured-output logic. |
| `manager.py` | Rotation, retries/back-off, fallback, time budget, error aggregation, health report. |
| `validation.py` | Strict MCQ validator and normaliser (shared by all providers). |
| `generate.py`, `protocol.py` | Entry points; long-standing public names are unchanged. |

### 2.1 What one question costs, step by step
1. Order = `[AI_DEFAULT_PROVIDER] + AI_FALLBACK_PROVIDERS` (fallbacks only if `AI_PROVIDER_FALLBACK_ENABLED`). Providers without a key are skipped.
2. Each provider gets a **share of the time budget** (the orchestrator's deadline split between the providers still to try, minimum 15 s) so one slow provider cannot starve the next.
3. Inside a provider: pick a usable key → build the request → send → interpret the answer as one provider-independent **category** (see the provider reference).
4. A successful answer is parsed as strict JSON, normalised, and validated. **Invalid output is counted and retried (max 3 per provider), never returned.**
5. The first valid question is returned with its metadata. If nothing works, one **safe, provider-neutral error** is returned (see §4).

Each provider is tried at most once per request, and the total number of HTTP attempts is bounded (≤ 8 per provider): fallback cannot loop.

### 2.2 The unified output contract
`question-generate-response.schema.json` — the *only* shape that leaves the engine, whatever the provider:

```jsonc
{ "question": { "question_text", "options": {"A","B","C","D"}, "correct_option", "explanation", "check" },   // exactly 4 options, 1 proposed answer
  "provider": "openai", "model": "gpt-4.1-mini", "key_slot": 2, "attempts": 1,                              // which provider/model wrote it (never a key)
  "context": { "class_name", "subject", "chapter", "topic"?, "difficulty" },                                // the selection, echoed from the REQUEST
  "generated_at": "2026-12-16T10:00:00Z",                                                                   // UTC
  "fallback": { "used": false, "default_provider": "gemini", "skipped": [ {"provider","problem"} ] } }
```
Go validates this against the schema, then checks `context` equals what it asked for; a mismatch is discarded as `invalid_ai_output` and nothing is saved.
The provider and model are stored on the question (`generation_provider`, `generation_model`); no provider-specific field exists anywhere downstream.

## 3. Verification is untouched
`VERIFIED` still requires **both** Rust and C++ to confirm; a disagreement is `NEEDS_REVIEW`; an unavailable engine is never success; the AI's own answer is only
a *proposal*. Provider code runs before verification and cannot bypass it (an invalid question never reaches the verification engines — tested).

## 4. Failure semantics and job consistency
Go makes **one engine call per question** and saves each question as soon as it is verified. Consequences:
- A provider failing mid-job costs *one* question's attempt; the next question simply continues (possibly on another provider). Nothing already saved is touched.
- The engine's final error distinguishes the situation (priority order): `ai_unavailable` (retryable) › `ai_bad_output` (retryable) › `quota_exhausted` (stop; `retry_after_s`) ›
  `ai_request_rejected` › `ai_not_configured` (no usable key; `details.reason`). Go stops the job on `quota_exhausted` / `ai_not_configured`, keeps what exists (**partial**),
  and shows a provider-by-provider summary built only from validated tokens (`gemini: rate_limited, openai: model_not_found`).
- **Resume** (`POST /api/v1/generation/jobs/{id}/resume`): continues the *same job, set and request id* for only `requested − saved` questions; the saved questions' texts are sent as
  "do not repeat", numbering continues, nothing already saved is regenerated or re-verified. One generation per teacher at a time still holds; a second call returns the running job.
- **Restart recovery** (`genbank.RecoverInterrupted`, at start-up): a job cut off by a restart keeps its saved questions (`partial`/`completed`), its set is released with the true counts,
  and an empty set is removed. Previously such a set stayed `generating` forever and could not be used for a test.
- Idempotency is unchanged: the same `request_id` returns the existing job.

## 5. Security model
- Keys live only in the engine process, passed by an **explicit allow-list** (`env_passthrough`, now with `PREFIX*` patterns of ≥ 8 characters so any number of key slots reach the engine without exposing other variables).
- A key can only be sent to an official provider host. The override variables are honoured only for exact loopback hosts and only when `HYBRID_ENV` is `development`/`testing`.
- Redirects are never followed; credentials travel in headers only; the model name is validated before it can reach a URL.
- Errors, health, logs and API responses contain categories and counts, never keys, headers or raw provider text (a provider that echoes the key in its error body is tested).
- Health (`system.health` → `/system/status.ai`) is computed from engine state and **never calls a provider**.

## 6. Adding another provider
1. `providers/<name>.py`: subclass `ProviderAdapter`, implement `build()` and `interpret_success()` / `interpret_error()`.
2. Add its official endpoint to `endpoints.OFFICIAL_BASE` (the trusted-host list is derived from it) and an instance to `providers.ADAPTERS`.
3. Add the name to `config.KnownProviders` (Go, `internal/config/ai.go`) and its key prefix to `engine.json` (`<PREFIX>_API_KEY*`, `AI_<NAME>_*`).
Key rotation, fallback, validation, normalisation, health, the response contract and the UI then work without further change.

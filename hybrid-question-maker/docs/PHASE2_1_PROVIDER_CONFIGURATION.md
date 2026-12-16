# HQM Phase 2.1 — Provider configuration reference

Bengali step-by-step guide: `PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md`. Template with comments: `../.env.example`.
Nothing in this file is a credential. **Every variable is optional**: with only the Phase 2 Gemini settings the system behaves exactly as before.

## 1. Environment variables (final names)

"Go" validates the value at start-up and **refuses to start** with a message naming the variable (never the value). "Engine" is the Python AI engine, which
re-parses it, replaces a bad value with the default and reports it in the health report.

### Keys
| Variable | Notes |
|---|---|
| `GEMINI_API_KEY`, `GEMINI_API_KEY_<n>` | Provider key slots. `<n>` is any number 1–9999; the plain name is slot 0. The same value in two variables is one slot. |
| `OPENAI_API_KEY`, `OPENAI_API_KEY_<n>` | idem |
| `GROQ_API_KEY`, `GROQ_API_KEY_<n>` | idem |
| `AI_MAX_KEY_SLOTS` | default `100`, range 1–1000: the most distinct keys read per provider (a typo cannot create thousands). |

Go counts keys (never stores them). The engine receives them through the pattern entries `GEMINI_API_KEY*`, `OPENAI_API_KEY*`, `GROQ_API_KEY*` in its manifest.

### Selection and fallback
| Variable | Default | Valid | Meaning |
|---|---|---|---|
| `AI_DEFAULT_PROVIDER` | `gemini` | `gemini`, `openai`, `groq` | tried first |
| `AI_FALLBACK_PROVIDERS` | every other provider, in canonical order | comma list of the same names | order of use after the default; providers without a key are skipped; duplicates ignored |
| `AI_PROVIDER_FALLBACK_ENABLED` | `true` | `true/false/1/0/yes/no/on/off` | `false` = never switch provider; the question fails with an explicit message |

### Models and output format
| Variable | Default | Meaning |
|---|---|---|
| `AI_GEMINI_DEFAULT_MODEL` | `gemini-3.5-flash-lite` | lower-case letters, digits, `. _ -` (it is part of the request path); a leading `models/` is accepted |
| `AI_OPENAI_DEFAULT_MODEL` | `gpt-4.1-mini` | letters, digits, `. _ : / -` |
| `AI_GROQ_DEFAULT_MODEL` | `llama-3.3-70b-versatile` | letters, digits, `. _ : / -` (e.g. `openai/gpt-oss-20b`) |
| `AI_GEMINI_STRUCTURED` | `schema` | `schema` → `json` → `off` ladder start; `1`=schema, `0`=off (old spelling) |
| `AI_OPENAI_STRUCTURED` | `schema` | strict JSON schema, or `json` / `off` |
| `AI_GROQ_STRUCTURED` | `json` | `json` works on every Groq model; `schema` only on models that support it |
| `AI_GEMINI_THINKING_LEVEL` | (not sent) | `minimal low medium high off` |
| `AI_OPENAI_REASONING_EFFORT`, `AI_GROQ_REASONING_EFFORT` | (not sent) | `none minimal low medium high xhigh` (reasoning models) |
| `AI_MAX_OUTPUT_TOKENS` | `8192` | 256–65536, per question |
| `AI_TEMPERATURE` | `0.9` | 0–2 |

The built-in default model names are only *fallbacks*; model catalogues change, so **set the model your account can use**. An unknown model is reported and skipped, never retried in a loop.

### Limits
| Variable | Default | Range | Meaning |
|---|---|---|---|
| `AI_PROVIDER_TIMEOUT_SECONDS` | `60` | 5–300 | per HTTP request (also bounded by the job deadline) |
| `AI_PROVIDER_MAX_RETRIES` | `2` | 0–5 | retries on the **same key** after a network error / 5xx, before the next key is used |
| `AI_KEY_PERMISSION_COOLDOWN_SECONDS` | `1800` | 60–86400 | how long a key that got HTTP 403 rests |

### Test-only (not documented in `.env.example` on purpose)
`AI_GEMINI_BASE_URL`, `AI_OPENAI_BASE_URL`, `AI_GROQ_BASE_URL`, plus `HYBRID_ENV`. An override is honoured **only** when `HYBRID_ENV` is `development` or `testing`
**and** the URL is exactly `http(s)://localhost | 127.0.0.1 | [::1]` (optional port/path; no user-info, query or fragment). In production, or for any other URL, it is ignored,
the official endpoint is used, and a notice is reported (a start-up warning in Go; `ai.notices` in the health report). It never makes the service unready.

## 2. The adapters

| | Gemini | OpenAI | Groq |
|---|---|---|---|
| Endpoint | `…generativelanguage.googleapis.com/v1beta/models/<model>:generateContent` | `…api.openai.com/v1/chat/completions` | `…api.groq.com/openai/v1/chat/completions` |
| API | Generative Language REST | Chat Completions (supported; the Responses API is newer — a later switch touches only `providers/openai.py`) | OpenAI-compatible Chat Completions |
| Auth | header `x-goog-api-key` | `Authorization: Bearer` | `Authorization: Bearer` |
| Token limit | `generationConfig.maxOutputTokens` | `max_completion_tokens` (not the deprecated `max_tokens`, which reasoning models refuse) | `max_completion_tokens` |
| Structured output (ladder, first → last) | `responseJsonSchema` → legacy `responseSchema` → `responseMimeType: application/json` → none | strict `json_schema` (all fields required, `check` nullable) → `json_object` → none | default `json_object` → (opt-in) `json_schema`, `strict:false` → none |
| Provider-specific handling | thought parts ignored; `thinkingConfig` dropped if the model refuses it; `RetryInfo.retryDelay`; per-day quota from `QuotaFailure` | `message.refusal` and `content_filter` = blocked; `insufficient_quota` = long park; refused `temperature` / `reasoning_effort` dropped | `json_validate_failed` (400) = bad *output* (its `failed_generation` text is never read); `<think>` blocks stripped; TPD/RPD = quota |

All adapters: the request is built per attempt from the model name, key and settings; the answer is turned into **one outcome category**; the text is parsed by the shared validator.
If a model rejects a feature (a 400 naming the schema / `response_format`, `temperature`, thinking or reasoning), the feature is dropped or the ladder steps down and the request is repeated
(not counted as a failed attempt, remembered per model, at most 6 times). If the output format is not enforced by the provider, the shared validator still enforces it.

## 3. Error handling table

| Category | Typical signal | Reaction |
|---|---|---|
| `rate_limited` | 429 (not daily) | park this key for `Retry-After` (else 60 s, max 900 s); next key. If *every* key clears within 10 s the engine waits (≤ 3 times) instead of failing |
| `quota_exhausted` | 429 daily / billing (`insufficient_quota`, TPD/RPD, `PerDay`) | park this key `Retry-After` or 1 h (60 s – 6 h); next key |
| `auth_invalid` | 401; Gemini 400 "API key not valid"; `invalid_api_key` | **disable this key for the life of the process**; next key |
| `permission_denied` | 403 | rest this key for `AI_KEY_PERMISSION_COOLDOWN_SECONDS`; next key; never a retry loop |
| `model_not_found` | 404; `model_not_found`; `model_decommissioned` | give this provider up for this question (no key can fix it) → fallback |
| `bad_request` | other 4xx | give this provider up → fallback |
| `blocked` | safety block / refusal | give this provider up → fallback |
| `unexpected_redirect` | 3xx | never followed; give this provider up |
| `server_error` / `network` | 5xx, 408, 409, 425, 529; no answer / timeout | back-off 0.5 s, 1 s, 2 s … (+≤20 % jitter), `AI_PROVIDER_MAX_RETRIES` times on the same key, then the next key |
| `bad_output` / `empty` / `truncated` | not JSON / not a valid MCQ / cut off | counted; after 3 for one provider → fallback |

When every provider has failed the engine returns **one** error: `ai_unavailable` › `ai_bad_output` › `quota_exhausted` (+`retry_after_s`) › `ai_request_rejected` › `ai_not_configured`
(`details.reason`: `missing | auth_failed | permission_denied`), with `details.providers` = `[{provider, problem}]`.

## 4. Health report (no provider is called to produce it)
`system.health` → `details.ai`; Go relays it in `GET /api/v1/system/status` → `ai.runtime` (from the monitor's cached check). Per provider:
`provider, configured, usable_key, ready, state, model, model_configured, structured_mode, is_default, fallback_position, key_slots{slots,usable,rate_limited,permission_denied,disabled},
rate_limited_for_s, requests_made, last_success_at (UTC), last_error_category, last_error_at, issues`.
`state` ∈ `not_configured | ready | rate_limited | auth_failure | unavailable`. Top level adds `default_provider, fallback_enabled, fallback_order, effective_order, issues, notices`.
The engine reports `degraded` (→ the orchestrator treats it as not ready) only for a real configuration **issue**; ignored test overrides are **notices**.

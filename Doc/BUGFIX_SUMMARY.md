# Phase 3 Bugfix Summary

## Confirmed bugs and root causes

1. **Gemini HTTP 400** — Default model alias `gemini-flash-lite-latest` is not a valid live API model ID. Replaced with verified `gemini-3.5-flash-lite` (and `gemini-2.5-flash-lite` as secondary).

2. **Fallback not triggered** — HTTP 400 for unknown models was mapped to non-retryable `provider_bad_request`, stopping the provider chain. Model-related 400s now map to `provider_misconfigured`; router continues on `provider_bad_request` / `provider_keys_exhausted` when fallbacks remain.

3. **Retry button** — `ParseOptions` failed on Mongo-stored options (type drift / extra keys). Added `NormalizeStoredOptions` and use it in the retry handler.

4. **Job status** — `saveResult` always wrote `Stage: done` / 100% even when AI/MCQ steps failed; frontend labelled failed as "Stopped". Backend keeps last failed stage; frontend shows "Failed" and caps progress below 100% on failure.

5. **Duplicate engines** — Hardened health-check loop capture, dedupe by name in health cache and `/engines` response, and frontend render.

## Tests run

- Python AI engine: all tests passed (including new invalid-model fallback and default-model tests).
- Go orchestrator: `go test ./...` ok.

Live Gemini calls and full Docker image build require production credentials / Render and were not executed in this environment.

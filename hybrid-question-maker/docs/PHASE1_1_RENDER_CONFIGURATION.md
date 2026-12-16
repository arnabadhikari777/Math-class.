> **HISTORICAL RECORD (Phase 1).** Some statements below were true for Phase 1 only (Gemini was only loaded and never called; a database name had to start with `hybrid`; `HYBRID_DB_ALLOW_NONEMPTY`). They are superseded by `PHASE2_1_ARCHITECTURE.md`, `PHASE2_1_PROVIDER_CONFIGURATION.md` and the current `.env.example`.

# PHASE 1.1 — Render Configuration

## Change

`HYBRID_DATABASE_NAME` is no longer hard-coded in the Blueprint.

### Before (Phase 1)

```yaml
- {key: HYBRID_DATABASE_NAME, value: hybrid_question_maker}   # must start with "hybrid"
```

### After (Phase 1.1)

```yaml
- {key: HYBRID_DATABASE_NAME, sync: false}   # set the real Atlas database name in the Dashboard
```

## Why

- The real Atlas database name may already be shared with other applications and need not start with `hybrid`.
- Blueprint `value:` would overwrite the dashboard on sync; `sync: false` leaves the operator’s value intact.
- Credentials (`HYBRID_MONGODB_URI`, secrets) remain `sync: false` and never appear in Git.

## Operator steps

1. Open Render Dashboard → service `hybrid-question-maker-api` → **Environment**.
2. Set `HYBRID_DATABASE_NAME` to the **actual** database name on your Atlas cluster (example: the same name other apps already use).
3. Confirm `HYBRID_MONGODB_URI` is the existing Atlas connection string (do not regenerate).
4. Do not put passwords or connection strings into `render.yaml`.

## Preserved environment variables

Unchanged names and roles:

| Variable | Notes |
|----------|--------|
| `HYBRID_MONGODB_URI` | Atlas URI; dashboard only |
| `HYBRID_SECRET_KEY` | May be `generateValue` on first create; keep existing |
| `INTERNAL_API_SECRET` | Same |
| `HYBRID_SSO_SECRET` | Must match Math Class `.env` |
| `HYBRID_SSO_ISSUER` | Default `math-class` |
| `HYBRID_SSO_AUDIENCE` | Default `hybrid-question-maker` |
| `HYBRID_FRONTEND_URL` | Public frontend origin |
| `HYBRID_ALLOWED_ORIGINS` | Math Class origin, etc. |
| `GEMINI_API_KEY_*` / `AI_GEMINI_*` | Loaded only; no Phase 1/1.1 requests |

## Service names

- `hybrid-question-maker-api` (Docker web)
- `hybrid-question-maker-web` (static)

No new or duplicate services were created. URLs in CSP / `VITE_API_BASE_URL` are unchanged unless the operator updates them for a custom domain.

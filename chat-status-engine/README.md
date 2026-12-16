# Chat Status Engine (Go + Rust on one Vercel project)

Presence (Go), message receipts and an optional notification retry queue (Rust) for the Arnab Math Class chat.
The Math Class backend (PythonAnywhere, SQLite) stays the source of truth for messages and for the sent/delivered/seen state;
this project only adds low-latency presence, a receipt mirror and (off by default) a Web Push sender.

Full setup in Bengali: `DEPLOYMENT_GUIDE_BN.md`. Bug-fix report and limitations: `docs/CHAT_STATUS_ENGINE_BUG_REPORT_BN.md`.

## Layout
| Path | What |
|---|---|
| `api/go/presence/index.go`, `api/go/health/index.go` | Vercel Go functions (thin) |
| `go-engine/{config,auth,httpx,db,models,presence}` | all Go logic + tests |
| `api/rust/{receipts,notifications,worker,health}.rs` | Vercel Rust functions (vercel_runtime 2.x, one `[[bin]]` each) |
| `rust-engine/src/*` | all Rust logic (config, auth, receipts, notifications queue, webpush, db, glue) |
| `tests/rust/*` | Rust integration tests |
| `scripts/vapid_key_to_raw.py`, `scripts/run_tests.sh` | key conversion, test runner |
| `vercel.json` | rewrites, function limits, one daily Cron |
| `.github/workflows/notification-worker.yml` | optional 5-minute external retry trigger |

## Endpoints (all JSON, `Authorization: Bearer <short-lived token from Math Class>`)
- Go: `POST /api/presence/heartbeat`, `POST /api/presence/disconnect`, `POST /api/presence/batch`, `GET /api/presence/user/<id>`, `GET /api/health`
- Rust: `POST /api/receipts/events` (signed event tokens), `POST /api/receipts/batch`, `GET /api/health/rust`
- Rust (only when `CHAT_NOTIFICATION_ENABLED=true`): `POST /api/notifications/{subscription,unsubscribe,enqueue}`, `GET /api/notifications/status`, `GET|POST /api/worker` (worker secret)

## Security model in one paragraph
HS256 tokens, strict issuer/audience/expiry/type, Bearer header only. A *status* token says who the student is, whether the session is
read-only, their own "show last seen" setting and the students they may look up. An *event* token is bound to actor, message, conversation,
sender, recipient and action and is issued by Math Class only after it stored that state in SQLite. The browser never supplies those IDs.
CORS is an exact allow-list (no `*`, no credentials). Rate limits, body-size limits, generic error messages, no secrets in responses or logs.

## Known limits
See the report. Most important: not deployed to a real Vercel here; Hobby Cron is once per day; Rust notification delivery is real code
but disabled by default and untested against real push services; rate limiting is per serverless instance.

## Local development
`go mod tidy` once (creates `go.sum`), `cargo build`, then `scripts/run_tests.sh` with a real MongoDB.

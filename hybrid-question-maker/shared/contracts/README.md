# Engine contracts (protocol v2)

The Go orchestrator and every engine exchange **JSON Lines** over the engine's standard input/output: one JSON object per line.
Go sends one request line and waits for exactly one response line. Engines never write unless asked.

Files: `schemas/*.schema.json` (JSON Schema 2020-12 - the normative definition), `requests/` and `responses/` (valid examples that the tests validate).

## Request (Go → engine) - `schemas/engine-request.schema.json`

```json
{"protocol_version":"2","request_id":"req-0000001","task_id":"task-0000001","operation":"system.ping","params":{},"deadline_ms":5000}
```
`request_id`, `task_id`: 8-64 characters `[A-Za-z0-9._-]`. `operation`: lowercase `namespace.name`. `params` (optional object). `deadline_ms` (optional integer 1-600000). No other fields.

## Response (engine → Go) - `schemas/engine-response.schema.json`

Success: `"ok":true,"status":"succeeded","data":{…},"error":null`. Failure: `"ok":false,"status":"failed","data":null,"error":{"code","message","retryable"}`.
`request_id` echoes the request; it is `null` only when the line could not be parsed. `engine` = `{name, version, language}` with language `python|rust|cpp|java`.

## Error codes (one shape everywhere: `schemas/error.schema.json`)

| Code | Raised by | Meaning |
|---|---|---|
| `invalid_json` | engine | the line is not JSON |
| `invalid_request` | engine | JSON but not a valid request (unknown/missing field, bad id/operation/params/deadline) |
| `unsupported_protocol` | engine | `protocol_version` is not `"2"` |
| `unsupported_operation` | engine, manager | operation not declared/implemented |
| `phase_boundary` | scheduler, manager | operation is outside Phase 1 (rejected before any engine is contacted) |
| `internal_error` | engine | unexpected failure inside the engine (retryable) |
| `engine_unavailable`, `engine_timeout`, `engine_crashed`, `invalid_engine_response` | manager | process missing / no answer in time / died / answer violates this contract |
| `task_rejected`, `cancelled` | scheduler | refused at assignment / caller cancelled |

## Phase 1 operations (the only ones)

| Operation | Data returned |
|---|---|
| `system.ping` | `{"pong":true}` |
| `system.health` | `{"state":"ready"|"degraded","uptime_ms":N,"phase":1,"details":{…}}` (`schemas/health.schema.json`) |
| `system.describe` | name, version, language, kind, phase, operations |
| `system.shutdown` | `{"stopping":true}`, then the process exits (sent by the Manager only) |

## Engine manifest - `schemas/engine-manifest.schema.json`

`engines/<language>/<engine>/engine.json` tells the Manager how to start an engine: `name`, `version`, `language`, `kind` (`ai|verification|utility`),
`protocol_version`, declared `operations`, `command` (relative to the manifest's folder), fixed `env`, `env_passthrough` (the only inherited variables),
`startup_timeout_ms`, `request_timeout_ms`. In Phase 1 a manifest declaring an operation outside the four above is refused.

## Other schemas

`api-envelope.schema.json` (every HTTP response), `mcq-question.schema.json` (the existing Question Bank record contract, preserved unchanged).

## How it is enforced

Go validates each request before sending and each response after receiving. `tests/conformance` starts all four engines and drives them with the same
21-message battery (valid, malformed, unknown fields, wrong protocol, business operations, ...), validating every reply with the Python `jsonschema` library.
The Go validator implements a subset of JSON Schema and refuses to load a schema that uses a keyword it cannot enforce.

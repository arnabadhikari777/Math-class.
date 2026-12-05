# shared/

Language-neutral contracts used by the Flask backend, the Go orchestrator, every engine and the frontend.

| File | Describes |
|---|---|
| `contracts/envelope.schema.json` | API response envelope (`ok`, `data`, `error`) - unchanged from Phase 1 |
| `contracts/engine-request.schema.json` | one line on an engine's stdin |
| `contracts/engine-response.schema.json` | one line on an engine's stdout (superset of the envelope semantics) |
| `contracts/engine-manifest.schema.json` | `engine.json` used for discovery |
| `contracts/job.schema.json` | job/processing status record |
| `contracts/examples/` | valid examples (also used by tests) |
| `conformance/` | pytest suite: schemas, examples, and every engine's real protocol behaviour |

```bash
cd shared/conformance
pip install -r ../../backend/requirements-dev.txt
HQM_ORCHESTRATOR_BIN=/path/to/orchestrator python -m pytest     # env var optional
```

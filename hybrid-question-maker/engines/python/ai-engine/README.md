# AI Engine (Python)

Independent engine for everything that talks to language models. **Phase 1.1 contains only the
protocol skeleton** (`describe`, `ping`). No LLM is called, no model is downloaded, and no question
is generated yet.

## Independence
- Talks to the world only through the JSON line protocol (`shared/contracts/engine-*.schema.json`).
- Imports nothing from the Go orchestrator or the Flask backend; runs and tests on its own.
- Provider API keys will arrive as **environment variables of the engine process**, never inside request JSON.
  (Added in a later phase; none exist now.)

## Planned operations (all answer `not_implemented` today)
| Operation | Purpose |
|---|---|
| `understand_question` | Parse/classify a source question (topic, type, difficulty) |
| `generate_questions` | Produce MCQs from understood content |
| `reason_math` | Step-by-step mathematical reasoning |
| `verify_answer` | Independently check a computed answer (LLM + symbolic check) |
| `list_models` | Report configured providers/models and their status |

## Intended internal layout (created when the code exists, not before)
`providers/` (one adapter per LLM API behind a common interface, model registry, key handling) -
`tasks/` (one module per operation above) - `verify/` (symbolic checks). Keep each provider swappable.

## Build / test
```bash
cd engines/python/ai-engine
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cd tests && python -m pytest          # protocol tests
echo '{"protocol_version":"1","request_id":"req-0000001","job_id":"job-0000001","operation":"ping"}' | PYTHONPATH=src python -m ai_engine
```

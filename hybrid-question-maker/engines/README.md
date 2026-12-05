# engines/

Independent engines, one folder each, every one with its own build file, tests, README and `engine.json`.

| Folder | Engine | Language | Build file |
|---|---|---|---|
| `go/backend-orchestrator` | backend orchestrator (coordinates all engines) | Go | `go.mod` |
| `python/pdf-extraction` | PDF extraction | Python | `requirements.txt` |
| `python/ai-engine` | AI integration, generation, reasoning, verification | Python | `requirements.txt` |
| `cpp/ocr-engine` | OCR | C++ | `CMakeLists.txt` |
| `cpp/image-processing` | image processing | C++ | `CMakeLists.txt` |

Phase 1.1: every engine is a protocol skeleton (`describe`, `ping`); real processing is Phase 2.
Communication contract, build instructions, dependencies and Phase 2 boundaries: `../docs/ENGINES.md`.
To add an engine: new folder + valid `engine.json` (schema in `../shared/contracts`); the discovery and
conformance suites pick it up automatically.

# Testing (Phase 2)

| Suite | Command | What it covers |
|---|---|---|
| PDF extraction | `cd engines/python/pdf-extraction/tests && python -m pytest` | every operation on real PDFs (English, Bengali plain, garbled Bengali, scanned, blank), page selection, images, errors, traversal, JSON-Lines subprocess |
| AI engine | `cd engines/python/ai-engine/tests && python -m pytest` | adapters over **real local HTTP servers** speaking OpenAI/Anthropic/Gemini formats, retries, timeouts, fallback, validation/repair, key handling, symbolic cross-checks, injection-safe parsing, local provider |
| Image processing | `cmake -S engines/cpp/image-processing -B /tmp/b && cmake --build /tmp/b && ctest --test-dir /tmp/b` | deskew angle, binarisation, rotation, diagram detection, crops, validation, path safety, source preservation |
| OCR | same for `engines/cpp/ocr-engine` | real Tesseract on Bengali/English/mixed images, regions, uncertain words, orientation, maths honesty, language data errors |
| Go | `cd engines/go/backend-orchestrator && go test ./tests/` | config, workspace/uploads, job store, auth/ownership, CORS, rate limit, cancel/queue/retry, API envelopes, **pipelines A-D with the real engines**, Mongo store (see below) |
| Contracts + parity | `cd shared/conformance && HQM_ORCHESTRATOR_BIN=<binary> python -m pytest` | schemas, examples, every engine speaks the protocol, **Go vs Flask API parity** (11 cases) |
| Flask (Phase 1) | `cd backend && python -m pytest tests` | unchanged compatibility backend |
| Frontend | `cd frontend && npm test` ; live: `HQM_E2E_API_URL=... HQM_E2E_KEY=... HQM_E2E_OTHER_KEY=... npm test` | file validation on real bytes, rendering/XSS safety (jsdom), and the client against a running Go API with real engines |
MongoDB integration tests (`tests/mongo_test.go`, `mongo_pipeline_test.go`) run only when `HYBRID_TEST_MONGODB_URI` is set, and use a throw-away `hybrid_test_*` database that is dropped afterwards.
Without the C++ builds or Python deps the real-engine Go tests skip with a message (they do not silently pass).
Not covered: a real browser (no visual/drag-and-drop test), real LLM providers (no API keys), a real MongoDB server, Docker/Render/Cloudflare deployments, load testing.

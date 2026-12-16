# question-export (Java)

Dedicated utility engine for future question-data formatting and export. It is **not** a backend and never controls
workflow: the Go orchestrator starts it, instructs it with JSON lines and stops it.

Phase 1 implements the protocol, lifecycle and health interface only - no export logic exists yet.

```
./build.sh          # javac (warnings are errors) + tests
./build.sh --no-test
```
Standard library only (no Maven/Gradle needed in Phase 1).

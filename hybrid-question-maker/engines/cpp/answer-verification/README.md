# answer-verification (C++)

C++ half of the answer-verification subsystem (independent verification algorithms, mathematical and computational
validation, performance-sensitive checks). It runs **only under the Go orchestrator**.

Phase 1 implements the protocol, lifecycle and health interface only - **no verification algorithm exists yet**.
There is intentionally no C engine: C is excluded from the architecture.

```
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

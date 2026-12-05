# OCR Engine (C++)

Independent native engine that will recognise text (and later math notation) in page images.
**Phase 1.1 contains only the protocol skeleton** (`describe`, `ping`); no OCR library is linked,
no language/model data is downloaded.

## Contract
JSON line protocol on stdin/stdout (`shared/contracts/engine-*.schema.json`). Images are passed by
reference (`input.refs`, kind `file`). `include/engine_protocol.hpp` is a small, dependency-free
protocol shim (also used, as a copy, by `image-processing`).

## Planned operations
`recognize_text`, `recognize_math` (Phase 2). Likely backend: Tesseract + Leptonica (system packages or
a vendored build - to be decided and verified on the target host in Phase 2, see docs/DEPLOYMENT.md).

## Build / test
Requires a C++17 compiler and CMake >= 3.16.
```bash
cd engines/cpp/ocr-engine
cmake -S . -B build
cmake --build build
(cd build && ctest --output-on-failure)
echo '{"protocol_version":"1","request_id":"req-0000001","job_id":"job-0000001","operation":"ping"}' | ./build/ocr_engine
```
`build/` is git-ignored; never commit binaries.

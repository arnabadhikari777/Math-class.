# Image Processing Engine (C++)

Independent native engine for image work in the question pipeline (clean-up before OCR, cropping
regions, locating diagrams). **Phase 1.1 contains only the protocol skeleton** (`describe`, `ping`);
no image library is linked.

## Contract
JSON line protocol on stdin/stdout (`shared/contracts/engine-*.schema.json`). Images are passed by
reference (`input.refs`, kind `file`); results that are images are returned as `output_refs`.

## Planned operations
`preprocess_image`, `crop_regions`, `detect_diagrams` (Phase 2). Library choice (OpenCV vs a small
vendored header library such as stb) is deferred to Phase 2 and must be verified on the target host.

## Build / test
Requires a C++17 compiler and CMake >= 3.16.
```bash
cd engines/cpp/image-processing
cmake -S . -B build
cmake --build build
(cd build && ctest --output-on-failure)
echo '{"protocol_version":"1","request_id":"req-0000001","job_id":"job-0000001","operation":"ping"}' | ./build/image_processing
```
`build/` is git-ignored; never commit binaries.

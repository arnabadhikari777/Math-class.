# Deployment readiness audit (final pass)

Scope: Render Docker deploy of the Go orchestrator + Python/C++ engines + MongoDB Atlas. Architecture, engine split and folder layout unchanged.

## Bugs found and fixed
| # | Bug | Effect | Fix |
|---|---|---|---|
| 1 | `engines/go/backend-orchestrator/go.sum` held hashes for the sandbox mirror paths (`github.com/golang/...`), not the real module paths in `go.mod`. The Dockerfile only ran `go mod tidy` when `go.sum` was missing. | `go build` in Docker fails: "missing go.sum entry" | Invalid `go.sum` removed; Dockerfile always runs `go mod tidy` (hashes verified against sum.golang.org); `GOTOOLCHAIN=local` |
| 2 | Both `CMakeLists.txt` declared `tests/*.cpp` targets unconditionally while `.dockerignore` removes `**/tests` | `cmake` configure fails in the Docker build stage (reproduced) | Test targets only configured when the test sources exist |
| 3 | Readiness reported "ready" when an engine manifest was absent (it only pinged discovered engines) | a broken image could look ready | `Config.RequiredEngines` (the four approved engines) must all be installed and answer |
| 4 | Placeholder or malformed MongoDB URIs (`<db_password>`, unescaped `@`) were retried for ~30 s and reported as "unreachable" | confusing deploy failures | Offline URI validation + placeholder detection, exit 2 at once; secret-free hints for auth / DNS / network-access failures |
| 5 | `render.yaml` had no explicit `plan` | plan default not guaranteed | `plan: free` set explicitly (choose a paid plan for real OCR load) |
| 6 | `.env.example` had no MongoDB placeholder / encoding guidance | | placeholder example and URL-encoding note added |

## Verified by running (Ubuntu 24.04 sandbox)
C++ engines (OpenCV 4.6, Tesseract 5.3): build + ctest 2/2 each; also built from a tests-less copy like the Docker context. Go: `go vet`, 54 tests (incl. MongoDB integration + end-to-end persistence against FerretDB 1.24). Python engines 13 + 23 tests, Flask backend 37, conformance 28 (against the real binary), frontend typecheck/build/17 tests (incl. 6 e2e against a live orchestrator). Production-mode runs: missing/invalid/placeholder/unreachable MongoDB, no password in logs, readiness 503 while MongoDB is down and recovery, jobs surviving a restart, `deployment/verify-install.sh` on an image-like tree.

## Not verified
Docker image build (no Docker), real MongoDB Atlas (FerretDB used), Render deploy, Render Root Directory semantics (docs disagree between pages, both variants documented in `DEPLOYMENT_GUIDE_BN.md`), `go mod tidy` against the real module proxy (blocked in the sandbox; the sandbox go.mod mirror build was used instead), memory of large PDFs on a 512 MB instance.

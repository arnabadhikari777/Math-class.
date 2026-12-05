# Deployment

Findings below come from the hosts' own documentation (links at the end), checked on 2026-12-03.
Items marked **unverified** were not tested and must be tested with a real deploy before relying on them.

## What must be deployed
| Unit | Contents | Constraint |
|---|---|---|
| Backend bundle | Go orchestrator **+** the Python and C++ engines **+** a work directory | engines are child processes, so they must live on the same host as Go |
| Frontend | static files | separate host |
| Math Class (existing) | repo root | unchanged, PythonAnywhere, do not touch |

## Hosting findings
| Host | Go | C++ | Python | Verdict for Hybrid |
|---|---|---|---|---|
| **Render** | native runtime | **not a native runtime**; use Docker | native | **Target for the backend bundle** |
| **PythonAnywhere** | web apps must be WSGI (Python); a Go HTTP server cannot be a web app | no evidence it can be hosted; compiling/running there is **unverified** | yes | **Not a target** for the orchestrator or C++ engines |
| **Cloudflare Pages** | - | - | - | **Candidate** for the static frontend - hosting is **not decided yet**; any static host works |

### Render
- Native runtimes: Node/Bun, Python, Ruby, Go, Rust, Elixir. Anything else (C++ included) needs a Docker image.
- Because the bundle mixes Go, Python and C++, plan a **Docker deploy** (build Go and C++ in build stages, run with Python available). `deployment/Dockerfile` (added in Phase 2, see below) builds it.
  Whether Render's native Go runtime also offers the C++ toolchain/Tesseract at runtime is **unverified**; Docker avoids the question.
- Free web services spin down after 15 minutes without traffic and take about a minute to start again; the local filesystem is not persistent. Work files are temporary; results must go to MongoDB.
- `deployment/render.yaml` now describes the Go/Docker service; the Phase 1 Flask blueprint is kept as `deployment/render.flask-legacy.yaml`.
- MongoDB Atlas must allow Render's outbound IPs.

### PythonAnywhere
- Web apps run any **WSGI** framework; no Go server. The Flask `hqm` API could technically be a WSGI app (`deployment/pythonanywhere_wsgi.py`), but it is being superseded.
- Free accounts reach the internet only through an allow-list proxy (sites with a public documented API); paid accounts have unrestricted access. Whether MongoDB Atlas is reachable from a free account is **unverified** (the list was not inspected); do not depend on it.
- Always-on tasks exist only on paid plans. A 2015 PythonAnywhere post says they cannot be used to run a server; that is old and **unverified** today.
- Conclusion: keep PythonAnywhere for Math Class. Do not plan the orchestrator or native engines there.

### Cloudflare Pages (one possible frontend host - not a decision)
- Pages builds from Git with a configurable root directory, build command and output directory; Vite projects use `npm run build` and `dist`.
- Phase 2 frontend: Vite project. Cloudflare Pages settings: root directory `hybrid-question-maker/frontend`, build command `npm run build`, output `dist`, environment variable `NODE_VERSION=22` and `VITE_API_BASE_URL=https://<render-service>.onrender.com` (public URL, not a secret). `public/_headers` sets CSP and security headers; `public/config.json` can override the API URL at runtime without a rebuild.
- Add the Pages origin to `HYBRID_ALLOWED_ORIGINS`.

## Phase 2 deployment
### Backend on Render (Docker)
1. Nothing to do for `go.sum`: the Dockerfile always runs `go mod tidy` (hashes verified against sum.golang.org). The `go.sum` that shipped earlier held hashes for the sandbox mirror paths and would have broken the Docker build; it was removed. Optionally run `go mod tidy` locally and commit the real one.
2. Render Dashboard > New > Blueprint > this repo > blueprint path `hybrid-question-maker/deployment/render.yaml` (or create a Docker Web Service by hand with Docker context `hybrid-question-maker`, Dockerfile `hybrid-question-maker/deployment/Dockerfile`, health check `/api/v1/health`).
3. Set the secrets in the dashboard: `HYBRID_MONGODB_URI`, `HYBRID_API_KEYS` (`name:role:key`, keys >= 32 chars), `HYBRID_ALLOWED_ORIGINS` (your Pages origin), and optionally `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY`. `HYBRID_SECRET_KEY` and `INTERNAL_API_SECRET` are generated.
4. Atlas: allow Render's outbound IPs; use the **dedicated** database `hybrid_question_maker` (the service refuses databases whose name does not start with `hybrid` and databases that already hold other apps' collections).
5. After the first deploy check `GET /api/v1/health/ready`: it must report `database` and all four `engines` as `ok`.
The image (Ubuntu 24.04, two stages): the build stage compiles both C++ engines (OpenCV, Tesseract/Leptonica) and the Go binary; the runtime stage adds Python 3 with a virtualenv (pinned PyMuPDF, pypdf, sympy), the native libraries and the OCR language data (`ben`, `eng`, `osd`), and runs
`deployment/verify-install.sh` as a build step - the **build fails** if a library, language file, Python dependency or engine binary is missing or an engine does not answer the protocol. It runs as a non-root user; work files live in `HYBRID_WORK_DIR` (`/data/work`) and are deleted after `HYBRID_WORK_TTL_HOURS`.
Sizing: each concurrent OCR job needs a few hundred MB; the blueprint starts with `HYBRID_MAX_JOBS=1`. Free instances sleep after 15 minutes idle; the first request after that waits for the cold start, and running jobs are lost on restart (they are marked `failed` with `error.code=interrupted`, retryable, when the service comes back).
Rollback: redeploy the previous deploy in Render. Math Class is unaffected.

### Frontend hosting (undecided)
Whatever static host is chosen: build with `npm run build` (output `dist/`), set `VITE_API_BASE_URL` (or edit `public/config.json`) to the Render URL, and add the frontend's exact origin to `HYBRID_ALLOWED_ORIGINS` on Render.
Users type their access key into the page; it lives in `sessionStorage` for that tab only and is sent only to the configured API. The bundle contains no keys, no MongoDB credentials and no secrets.

### Verification status (honest)
| Item | Status |
|---|---|
| Go, Python, C++ engines, pipelines, API, frontend client | built and tested locally on Ubuntu 24.04 (see `docs/PHASE2_REPORT.md`) |
| `deployment/verify-install.sh` | run on the development machine; passes |
| `deployment/Dockerfile` | **not built** - Docker was not available in the sandbox (final audit: build-stage commands and runtime libraries were checked by hand, see `docs/DEPLOYMENT_AUDIT.md`). Package names were checked with `apt-cache`, the build steps mirror the commands that worked locally, but the first real `docker build` may need small fixes |
| `render.yaml`, Render runtime, Atlas connectivity from Render | **not deployed / not tested** |
| Cloudflare Pages build and the `_headers` CSP | **not deployed**; `npm run build` was run locally |
| Go MongoDB driver against a real MongoDB server | tested against **FerretDB 1.24** (MongoDB wire protocol), not MongoDB itself |

## Math Class (PythonAnywhere)
Unchanged. Nothing in this project moves or modifies it; the Flask `hqm` API can still run as a WSGI app there (`deployment/pythonanywhere_wsgi.py`), but the Go orchestrator, Python/C++ engines and OCR cannot be hosted there (see findings above).

## Sources
- Render: native runtimes https://render.com/docs/native-environments, language support https://render.com/docs/language-support, Docker https://render.com/docs/docker, FAQ (free-instance spin-down) https://render.com/docs/faq
- PythonAnywhere: allow-list https://help.pythonanywhere.com/pages/RequestingAllowlistAdditions/ and https://www.pythonanywhere.com/wiki/403ForbiddenError, always-on tasks https://help.pythonanywhere.com/pages/AlwaysOnTasks and https://blog.pythonanywhere.com/172
- Cloudflare Pages: https://developers.cloudflare.com/pages/configuration/build-configuration/

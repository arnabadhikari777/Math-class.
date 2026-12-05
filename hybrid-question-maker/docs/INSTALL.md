# Local installation (Ubuntu/Debian; other systems: use the equivalent packages)

## 1. System packages
```bash
sudo apt-get install -y golang-go cmake g++ pkg-config python3 python3-venv \
  libopencv-dev libtesseract-dev libleptonica-dev \
  tesseract-ocr-eng tesseract-ocr-ben tesseract-ocr-osd
```
Versions verified in Phase 2: Go 1.22.2, g++ 13.3, CMake 3.28+, OpenCV 4.6.0, Tesseract 5.3.4, Leptonica 1.82, Python 3.12, Node 22.

### OCR language data
`ben` (Bengali), `eng` (English) and `osd` (orientation detection) are required. Check: `tesseract --list-langs`.
The standard Ubuntu packages (`tesseract-ocr-ben`, `1:4.1.0`) are the *fast* models; for better Bengali accuracy download `ben.traineddata` from the
`tessdata_best` repository (https://github.com/tesseract-ocr/tessdata_best) into a folder of your choice and set `HQM_TESSDATA_DIR` (or `TESSDATA_PREFIX`) to it - it must also contain `eng` and `osd`.
`equ.traineddata` (equations) is **not** installed; maths recognition is explicitly approximate (see ENGINE_OPERATIONS.md). No model is downloaded automatically.

## 2. Python engines
```bash
python3 -m venv .venv && . .venv/bin/activate
for r in engines/python/*/requirements.txt; do pip install -r "$r"; done      # PyMuPDF, pypdf, sympy (pinned)
pip install pytest jsonschema                                                     # tests only
```
Put this venv first on `PATH` when starting the orchestrator (engines run `python3 -m <package>` with `PYTHONPATH=src` from their manifest).

## 3. C++ engines
```bash
for e in image-processing ocr-engine; do cmake -S engines/cpp/$e -B engines/cpp/$e/build && cmake --build engines/cpp/$e/build -j; done
```
The manifests expect `./build/image_processing` and `./build/ocr_engine` inside each engine folder.

## 4. Go orchestrator
```bash
cd engines/go/backend-orchestrator
go mod tidy                      # first time: downloads the official MongoDB driver and writes go.sum (commit it)
go build -o bin/orchestrator ./cmd/orchestrator
```
`go.sandbox.mod` exists only because the sandbox used to develop Phase 2 could not reach `go.mongodb.org`/`golang.org` (it maps them to GitHub mirrors). Normal machines ignore it.

## 5. Run locally (no MongoDB needed for a first try)
```bash
export HYBRID_ENV=development HYBRID_STORE=memory HYBRID_AUTH_DISABLED=1 HYBRID_ENGINES_DIR=$PWD/engines HYBRID_WORK_DIR=$PWD/work \
       HYBRID_ALLOWED_ORIGINS=http://localhost:5173
engines/go/backend-orchestrator/bin/orchestrator serve        # http://localhost:8080
cd frontend && npm ci && VITE_API_BASE_URL=http://localhost:8080 npm run dev
```
With keys instead of `HYBRID_AUTH_DISABLED`: `export HYBRID_API_KEYS="me:admin:$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')"` and type the key into the page's *Access key* box.
With MongoDB: unset `HYBRID_STORE`, set `HYBRID_MONGODB_URI` and `HYBRID_DATABASE_NAME=hybrid_question_maker`.

## 6. Verify the installation
`sh deployment/verify-install.sh path/to/orchestrator` checks Python dependencies, OCR language data, native libraries of both C++ engines and that every engine answers the protocol (the Docker build runs the same script).

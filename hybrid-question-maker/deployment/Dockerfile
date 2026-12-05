# syntax=docker/dockerfile:1
# Hybrid Question Maker - backend image for Render (Go orchestrator + Python engines + C++ engines).
# Build context: hybrid-question-maker/   (render.yaml sets dockerContext / dockerfilePath accordingly)
#   docker build -f deployment/Dockerfile -t hqm-backend .
# Base: Ubuntu 24.04 - the versions the engines were developed against (OpenCV 4.6, Tesseract 5.3, Go 1.22, Python 3.12).

# ---------------------------------------------------------------- build stage
FROM ubuntu:24.04 AS build
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates git golang-go cmake g++ make pkg-config \
      libopencv-dev libtesseract-dev libleptonica-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src

# C++ engines (OpenCV, Tesseract C++ API + Leptonica)
COPY engines/cpp ./engines/cpp
RUN set -eux; for e in image-processing ocr-engine; do \
      cmake -S engines/cpp/$e -B engines/cpp/$e/build -DCMAKE_BUILD_TYPE=Release; \
      cmake --build engines/cpp/$e/build --parallel "$(nproc)" --target "$(echo $e | tr - _)"; \
    done

# Go orchestrator (official MongoDB Go driver).
# `go mod tidy` ALWAYS runs here: it downloads the modules and (re)writes go.mod/go.sum with hashes verified against
# sum.golang.org. A committed go.sum is therefore optional - and a stale or wrong one can no longer break the build.
# GOTOOLCHAIN=local: never download another Go toolchain during the build (Ubuntu 24.04 ships Go 1.22).
COPY engines/go ./engines/go
WORKDIR /src/engines/go/backend-orchestrator
ENV GOTOOLCHAIN=local
RUN set -eux; go mod tidy; \
    CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/orchestrator ./cmd/orchestrator

# ---------------------------------------------------------------- runtime stage
FROM ubuntu:24.04 AS runtime
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates python3 python3-venv \
      libopencv-core406t64 libopencv-imgproc406t64 libopencv-imgcodecs406t64 libopencv-photo406t64 \
      libtesseract5 liblept5 libgomp1 \
      tesseract-ocr-eng tesseract-ocr-ben tesseract-ocr-osd \
    && rm -rf /var/lib/apt/lists/*

# Python engines in an isolated virtualenv (pinned requirements per engine)
COPY engines/python /app/engines/python
RUN set -eux; python3 -m venv /opt/venv; \
    /opt/venv/bin/pip install --no-cache-dir --upgrade pip; \
    for r in /app/engines/python/*/requirements.txt; do /opt/venv/bin/pip install --no-cache-dir -r "$r"; done

# C++ engine binaries keep the relative path the manifests expect (./build/<binary>)
COPY --from=build /src/engines/cpp/image-processing/engine.json /app/engines/cpp/image-processing/engine.json
COPY --from=build /src/engines/cpp/image-processing/build/image_processing /app/engines/cpp/image-processing/build/image_processing
COPY --from=build /src/engines/cpp/ocr-engine/engine.json /app/engines/cpp/ocr-engine/engine.json
COPY --from=build /src/engines/cpp/ocr-engine/build/ocr_engine /app/engines/cpp/ocr-engine/build/ocr_engine
COPY --from=build /out/orchestrator /app/bin/orchestrator
COPY shared/contracts /app/shared/contracts
COPY deployment/verify-install.sh /app/deployment/verify-install.sh

# The build FAILS here if a compiler-built binary, OCR language, Python dependency or native library is missing.
ENV PATH=/opt/venv/bin:$PATH HYBRID_ENGINES_DIR=/app/engines HYBRID_WORK_DIR=/data/work HYBRID_ENV=production PORT=8080
RUN chmod +x /app/deployment/verify-install.sh && /app/deployment/verify-install.sh

RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin hqm \
    && mkdir -p /data/work && chown -R hqm:hqm /data
USER hqm
WORKDIR /app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python3 -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/api/v1/health' % os.environ.get('PORT','8080'), timeout=3)" || exit 1
CMD ["/app/bin/orchestrator", "serve"]

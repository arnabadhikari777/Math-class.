# Hybrid Question Maker 2.0 - backend image: the Go orchestrator plus its four engines (Python, Rust, C++, Java).
# Build context: the hybrid-question-maker/ folder (see /render.yaml: dockerContext).
#
#   stage go     -> /out/hqm-orchestrator           (static binary)
#   stage rust   -> hqm-answer-verification-rust
#   stage cpp    -> hqm_answer_verification_cpp
#   stage java   -> build/classes
#   runtime      -> python3 + a headless JRE; everything laid out exactly where the engine.json manifests expect it
#
# The Assembly module is NOT part of the image (not linked into anything in Phase 1).

# ---------------------------------------------------------------- Go orchestrator
FROM golang:1.22-bookworm AS go
WORKDIR /src
COPY backend/go-orchestrator/go.mod backend/go-orchestrator/go.sum ./
RUN go mod download
COPY backend/go-orchestrator/ ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/hqm-orchestrator ./cmd/hqm-orchestrator

# ---------------------------------------------------------------- Rust engine
FROM rust:1.82-slim-bookworm AS rust
WORKDIR /src
COPY engines/rust/answer-verification/ ./
RUN cargo build --release --locked

# ---------------------------------------------------------------- C++ engine
FROM debian:bookworm-slim AS cpp
RUN apt-get update && apt-get install -y --no-install-recommends g++ cmake make && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY engines/cpp/answer-verification/ ./
# the shared verification test vectors (ctest runs them; CMake looks for them at ../../../shared from the source directory)
COPY shared/contracts/verification-vectors.json /shared/contracts/verification-vectors.json
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build --parallel && ctest --test-dir build --output-on-failure

# ---------------------------------------------------------------- Java engine
FROM eclipse-temurin:17-jdk-jammy AS java
WORKDIR /src
COPY engines/java/question-export/ ./
RUN sh ./build.sh

# ---------------------------------------------------------------- runtime
FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home hqm
WORKDIR /app

COPY --from=go   /out/hqm-orchestrator                                   /app/backend/hqm-orchestrator
COPY shared/contracts/                                                   /app/shared/contracts/

COPY engines/python/gemini-engine/engine.json                            /app/engines/python/gemini-engine/engine.json
COPY engines/python/gemini-engine/src/                                   /app/engines/python/gemini-engine/src/

COPY engines/rust/answer-verification/engine.json                        /app/engines/rust/answer-verification/engine.json
COPY --from=rust /src/target/release/hqm-answer-verification-rust       /app/engines/rust/answer-verification/target/release/hqm-answer-verification-rust

COPY engines/cpp/answer-verification/engine.json                         /app/engines/cpp/answer-verification/engine.json
COPY --from=cpp  /src/build/hqm_answer_verification_cpp                  /app/engines/cpp/answer-verification/build/hqm_answer_verification_cpp

COPY engines/java/question-export/engine.json                            /app/engines/java/question-export/engine.json
COPY --from=java /src/build/classes/                                     /app/engines/java/question-export/build/classes/

ENV HYBRID_ENV=production \
    HYBRID_ENGINES_DIR=/app/engines \
    PYTHONDONTWRITEBYTECODE=1
USER hqm
EXPOSE 8080
# Liveness only (the Render health check uses /api/v1/health too); readiness is /api/v1/health/ready
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python3 -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/api/v1/health',timeout=4).status==200 else 1)"
CMD ["/app/backend/hqm-orchestrator", "serve"]

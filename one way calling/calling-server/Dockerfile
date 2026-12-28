# syntax=docker/dockerfile:1
# Build context: this folder (Render Root Directory: "one way calling/calling-server").

# ---------- 1) Native libraries ----------
FROM rust:1.82-bookworm AS native

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       gcc g++ make libopus-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src

COPY c ./c
COPY cpp ./cpp
COPY rust ./rust
COPY scripts/build_native.sh ./scripts/build_native.sh

RUN chmod +x scripts/build_native.sh \
    && ./scripts/build_native.sh \
    && for f in \
         libgoppo_audio.a \
         libgoppo_media.a \
         libgoppo_secure_media.a; do \
         test -s "native/lib/$f" || exit 1; \
       done

# ---------- 2) Go test stage ----------
FROM golang:1.22-bookworm AS test

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       gcc g++ libopus-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

ENV CGO_ENABLED=1
ENV GOFLAGS=-mod=mod

WORKDIR /src

COPY go.mod go.sum ./
RUN go mod download

COPY c/include ./c/include
COPY cpp/include ./cpp/include
COPY --from=native /src/native/lib ./native/lib
COPY cmd ./cmd
COPY internal ./internal

RUN test "$(go env CGO_ENABLED)" = "1"
RUN go vet ./...
RUN go test -count=1 ./...

# ---------- 3) Binary build stage ----------
FROM test AS build

RUN mkdir -p /out \
    && go build -trimpath -ldflags="-s -w" \
       -o /out/goppo-calling ./cmd/server

# ---------- 4) Runtime ----------
FROM debian:bookworm-slim AS runtime

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       libopus0 ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --no-create-home goppo

COPY --from=build --chown=root:root --chmod=0755 \
    /out/goppo-calling /usr/local/bin/goppo-calling

# Fail the build when any shared library is missing.
RUN set -eu; \
    ldd /usr/local/bin/goppo-calling > /tmp/goppo.ldd; \
    if grep -q "not found" /tmp/goppo.ldd; then \
      cat /tmp/goppo.ldd; \
      exit 1; \
    fi; \
    rm -f /tmp/goppo.ldd

# Run native self-test with the actual binary in the final runtime image.
RUN /usr/local/bin/goppo-calling -selftest

USER goppo

ENV PORT=8080
ENV REQUIRE_NATIVE=true

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=4s --start-period=10s \
  CMD curl -fsS "http://127.0.0.1:${PORT}/ready" || exit 1

ENTRYPOINT ["/usr/local/bin/goppo-calling"]

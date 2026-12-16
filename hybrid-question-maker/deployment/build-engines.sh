#!/bin/sh
# Builds everything locally (what the Docker image does, without Docker) and runs each component's own tests.
#   usage: deployment/build-engines.sh [--no-test]
# Needs: go 1.22+, cargo (Rust 1.70+), cmake + g++, a JDK 17+, python3, node 20+ (frontend only), nasm (assembly probe only).
set -eu
HQM="$(cd "$(dirname "$0")/.." && pwd)"
TEST=1; [ "${1:-}" = "--no-test" ] && TEST=0
say() { printf '\n=== %s\n' "$1"; }

say "Go orchestrator"
( cd "$HQM/backend/go-orchestrator" && go build -o bin/hqm-orchestrator ./cmd/hqm-orchestrator )

say "Rust engine"
( cd "$HQM/engines/rust/answer-verification" && cargo build --release --locked )
[ $TEST = 1 ] && ( cd "$HQM/engines/rust/answer-verification" && cargo test --locked )

say "C++ engine"
( cd "$HQM/engines/cpp/answer-verification" && cmake -S . -B build -DCMAKE_BUILD_TYPE=Release >/dev/null && cmake --build build --parallel )
[ $TEST = 1 ] && ( cd "$HQM/engines/cpp/answer-verification" && ctest --test-dir build --output-on-failure )

say "Java engine"
( cd "$HQM/engines/java/question-export" && if [ $TEST = 1 ]; then ./build.sh; else ./build.sh --no-test; fi )

say "Python engine (no build step)"
if [ $TEST = 1 ]; then ( cd "$HQM/engines/python/gemini-engine" && python3 -m pytest tests -q ); fi

say "Frontend"
( cd "$HQM/frontend" && node scripts/build.mjs )

printf '\nAll components built. Orchestrator binary: backend/go-orchestrator/bin/hqm-orchestrator\n'

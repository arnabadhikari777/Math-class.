#!/usr/bin/env bash
# Runs every automated suite of the Camera Calling Service. Needs: gcc g++ cargo go libopus-dev (+ coturn and openssl for the real-TURN tests).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
FAIL=0
step() { echo; echo "================ $* ================"; }
run()  { "$@" || { echo "FAILED: $*"; FAIL=1; }; }
step "native libraries (C, C++, Rust unit tests + build)"; run bash ./scripts/build_native.sh
step "C + C++ under AddressSanitizer / UndefinedBehaviorSanitizer"
mkdir -p native/obj
run gcc -std=c11 -g -O1 -fsanitize=address,undefined -fno-sanitize-recover=all -Ic/include c/src/goppo_audio.c c/tests/test_audio.c -o native/obj/test_audio_asan -lopus -lm
run native/obj/test_audio_asan
run gcc -std=c11 -g -O1 -fsanitize=address,undefined -c -Ic/include c/src/goppo_audio.c -o native/obj/a_asan.o
run g++ -std=c++17 -g -O1 -fsanitize=address,undefined -fno-sanitize-recover=all -Ic/include -Icpp/include cpp/src/media_engine.cpp cpp/tests/test_media.cpp native/obj/a_asan.o -o native/obj/test_media_asan -lopus -lm
run native/obj/test_media_asan
step "Go: vet, build with CGO, tests with the race detector (real-coturn tests skip when turnserver is missing)"
(export CGO_ENABLED=1 && run go vet ./... && run go build ./... && run go test -race -count=1 ./... 2>&1 | grep -v "ws read")
step "Engine binary self-test"; run bash ./scripts/build_all.sh >/dev/null
echo; echo "End-to-end (real engine + Flask + WebRTC + camera.js): cd ../tests/e2e && npm install && node harness.mjs"
[ "$FAIL" = 0 ] && echo "ALL MANDATORY SUITES PASSED" || echo "SOME SUITES FAILED"; exit $FAIL

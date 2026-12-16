#!/usr/bin/env bash
# Reproduce the engine tests. Needs: Go 1.22+, Rust (stable), Python 3 with the Math Class project next to this folder,
# and a MongoDB server (a throw-away database is created and dropped; NEVER point this at production).
#
#   CHAT_TEST_MONGO_URI=mongodb://127.0.0.1:27017 MATH_CLASS_DIR=../Math-class ./scripts/run_tests.sh
#
# Use a REAL MongoDB (or Atlas test cluster). FerretDB-like emulators do not make findAndModify / conditional updates atomic,
# so the concurrency tests can fail there even though the code is correct.
set -euo pipefail
: "${CHAT_TEST_MONGO_URI:?set CHAT_TEST_MONGO_URI}"
MC="${MATH_CLASS_DIR:-../Math-class}"
FIX="$(mktemp /tmp/engine_fixture.XXXXXX.json)"
export CHAT_E2E_FIXTURE="$FIX"

echo "== Math Class: Python tests (also writes signed tokens for the Go/Rust cross tests)"
( cd "$MC" && ENGINE_FIXTURE_OUT="$FIX" python -m pytest tests/test_chat_status_engine.py -q -p no:cacheprovider )

echo "== Go (needs go.sum: run 'go mod tidy' once)"
go vet ./go-engine/... ./api/go/...
go test -count=1 ./go-engine/...

echo "== Rust"
cargo build
cargo test

echo "== Math Class: whole suite"
( cd "$MC" && python -m pytest tests -q -p no:cacheprovider )
echo "ALL DONE"

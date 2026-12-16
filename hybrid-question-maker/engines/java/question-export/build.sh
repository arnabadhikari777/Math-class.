#!/bin/sh
# Builds build/classes (the engine) and runs the tests. Needs a JDK 17+ (javac). Usage: ./build.sh [--no-test]
set -eu
cd "$(dirname "$0")"
rm -rf build && mkdir -p build/classes build/test-classes
javac --release 17 -Xlint:all -Werror -d build/classes src/main/java/hqm/questionexport/*.java
if [ "${1:-}" != "--no-test" ]; then
  javac --release 17 -d build/test-classes -cp build/classes tests/ProtocolTest.java
  java -cp build/classes:build/test-classes hqm.questionexport.ProtocolTest
fi

#!/bin/sh
# Assembles src/*.asm into build/libhqm_asm.a and runs the ABI probe test. Needs nasm, ar and g++.
set -eu
cd "$(dirname "$0")"
rm -rf build && mkdir build
for f in src/*.asm; do nasm -f elf64 -Wall -Werror -o "build/$(basename "$f" .asm).o" "$f"; done
ar rcs build/libhqm_asm.a build/*.o
g++ -std=c++17 -Wall -Wextra -o build/abi_probe_test tests/abi_probe_test.cpp build/libhqm_asm.a
./build/abi_probe_test

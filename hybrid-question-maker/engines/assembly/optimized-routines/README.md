# optimized-routines (Assembly)

A **separate, optional** module for future low-level optimisation (x86-64, NASM, System V ABI). Phase 1 deliberately
contains no real functionality.

What exists: `src/abi_probe.asm`, a one-instruction build-pipeline probe (`hqm_asm_abi_version`) that proves the module can
be assembled, archived and called through the C ABI. `./build.sh` assembles it and runs `tests/abi_probe_test.cpp`.

Rules:

1. Assembly **never controls the application workflow**. It is a library of leaf routines: no I/O, no system calls, no
   state, no knowledge of engines, tasks or the database.
2. It is **not linked into the main application** (Go) or any engine in Phase 1. A routine is added here only after a
   profiled need exists, and is then linked by exactly one owner (for example the C++ verification engine) through a plain
   C-ABI header.
3. Every routine needs a portable C++ reference implementation and a test comparing both.
4. Not built by the Docker image or by Render in Phase 1.

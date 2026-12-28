# Test report
| Suite | Result |
|---|---|
| Math Class Python tests (incl. chat, HQM integration, Chat Status Engine integration, security, migrations) | 839 run, 0 failures, 0 errors, 10 skipped |
| Go tests, race detector, real local coturn | 40 passed, 0 failed, 0 skipped |
| Rust unit tests | 7 passed |
| C and C++ tests, also under ASan/UBSan | passed |
| End-to-end: real engine, Flask, WebRTC (`wrtc`), real `camera.js` in jsdom | 223/223 checks |
| Clean copy of `calling-server/` only: native build, vet, test, self-test | passed |

Baseline of your upload: 835 Python tests with 1 failure; engine suites passed; end-to-end 146/154 (the failures were the app's
request rate limit being hit across scenarios; the harness now resets it between scenarios).
The new signed-out, offline and slow-Allow tests fail on the old `camera.js` and pass now.

## NOT verified
- Docker image build (no Docker here; Go 1.22 and Rust 1.82 were used, matching the image versions)
- Render and PythonAnywhere deployment
- Real phones and browsers, real camera/microphone prompts, different networks
- Your TURN provider
- HQM's and Chat Status Engine's own service test suites (their code was not changed)
- Python tests marked skipped (10, optional tools missing)

# answer-verification (Rust)

Rust half of the answer-verification subsystem. Responsibilities (later phases): verification logic, data validation,
reliable result handling. It runs **only under the Go orchestrator**, which sends it instructions as JSON lines
(see `shared/contracts`).

Phase 1 implements the protocol, lifecycle and health interface only - **no verification algorithm exists yet**.

```
cargo build --release --locked   # -> target/release/hqm-answer-verification-rust
cargo test --locked
```

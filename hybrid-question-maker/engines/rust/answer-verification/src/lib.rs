//! Protocol v2 for the Rust answer-verification engine (JSON Lines over stdin/stdout).
//!
//! The engine never speaks first and never works on its own: every action answers a request line sent by the Go
//! orchestrator. It cannot contact another engine. Phase 2 adds the `answer.verify` operation (see verify.rs).

use serde_json::{json, Map, Value};
use std::sync::OnceLock;
use std::time::Instant;

pub const NAME: &str = "answer-verification-rust";
pub const VERSION: &str = "0.2.0";
pub const LANGUAGE: &str = "rust";
pub const PROTOCOL: &str = "2";
pub const OPERATIONS: [&str; 5] = ["system.ping", "system.health", "system.describe", "system.shutdown", "answer.verify"];

pub mod verify;

static STARTED: OnceLock<Instant> = OnceLock::new();

/// Call once at process start so uptime is measured from there.
pub fn mark_started() {
    let _ = STARTED.set(Instant::now());
}

struct EngineError {
    code: &'static str,
    message: String,
    retryable: bool,
}

fn err(code: &'static str, message: &str) -> EngineError {
    EngineError { code, message: message.to_string(), retryable: false }
}

fn valid_id(s: &str) -> bool {
    (8..=64).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'_' || b == b'-')
}

fn valid_operation(s: &str) -> bool {
    if s.len() > 80 {
        return false;
    }
    let parts: Vec<&str> = s.split('.').collect();
    parts.len() >= 2
        && parts.iter().all(|p| {
            let mut c = p.chars();
            matches!(c.next(), Some(f) if f.is_ascii_lowercase()) && c.all(|x| x.is_ascii_lowercase() || x.is_ascii_digit() || x == '_')
        })
}

fn response(rid: Option<&str>, result: Result<Value, EngineError>) -> Value {
    let (ok, data, error) = match result {
        Ok(d) => (true, d, Value::Null),
        Err(e) => (false, Value::Null, json!({"code": e.code, "message": e.message, "retryable": e.retryable})),
    };
    json!({
        "protocol_version": PROTOCOL,
        "request_id": rid,
        "engine": {"name": NAME, "version": VERSION, "language": LANGUAGE},
        "ok": ok,
        "status": if ok { "succeeded" } else { "failed" },
        "data": data,
        "error": error
    })
}

/// Validates one request line. Ok = (request_id, operation); Err = (request_id if known, error).
fn parse(line: &str) -> Result<(String, String, Value), (Option<String>, EngineError)> {
    let v: Value = serde_json::from_str(line).map_err(|_| (None, err("invalid_json", "Request line is not valid JSON")))?;
    let obj: &Map<String, Value> = v.as_object().ok_or((None, err("invalid_request", "Request must be a JSON object")))?;
    let rid = obj.get("request_id").and_then(|x| x.as_str()).filter(|s| valid_id(s)).map(String::from);
    let bad = |e: EngineError| (rid.clone(), e);
    match obj.get("protocol_version") {
        Some(Value::String(p)) if p == PROTOCOL => {}
        Some(Value::String(_)) => return Err(bad(err("unsupported_protocol", "Only protocol_version 2 is supported"))),
        _ => return Err(bad(err("invalid_request", "protocol_version is required"))),
    }
    const KEYS: [&str; 6] = ["protocol_version", "request_id", "task_id", "operation", "params", "deadline_ms"];
    if obj.keys().any(|k| !KEYS.contains(&k.as_str())) {
        return Err(bad(err("invalid_request", "Unknown field in request")));
    }
    for k in ["request_id", "task_id"] {
        match obj.get(k) {
            Some(Value::String(s)) if valid_id(s) => {}
            _ => return Err(bad(err("invalid_request", "request_id/task_id is missing or invalid"))),
        }
    }
    let op = match obj.get("operation") {
        Some(Value::String(s)) if valid_operation(s) => s.clone(),
        _ => return Err(bad(err("invalid_request", "operation is missing or invalid"))),
    };
    if let Some(p) = obj.get("params") {
        if !p.is_object() {
            return Err(bad(err("invalid_request", "params must be an object")));
        }
    }
    if let Some(d) = obj.get("deadline_ms") {
        let ok = d.as_i64().map(|n| (1..=600000).contains(&n)).unwrap_or(false);
        if !ok {
            return Err(bad(err("invalid_request", "deadline_ms must be an integer between 1 and 600000")));
        }
    }
    let params = obj.get("params").cloned().unwrap_or(Value::Null);
    Ok((rid.expect("validated above"), op, params))
}

fn health() -> Value {
    let up = STARTED.get().map(|s| s.elapsed().as_millis() as u64).unwrap_or(0);
    json!({
        "state": "ready",
        "uptime_ms": up,
        "phase": 2,
        "details": {"role": "independent answer verification (f64, recursive descent)", "algorithms_implemented": 3, "methods": ["text_arithmetic", "arithmetic_value", "equation_substitution"]}
    })
}

/// Handles one line. Returns the response and whether the process should keep running.
pub fn handle_line(line: &str) -> (Value, bool) {
    match parse(line) {
        Err((rid, e)) => (response(rid.as_deref(), Err(e)), true),
        Ok((rid, op, params)) => {
            let result = match op.as_str() {
                "system.ping" => Ok(json!({"pong": true})),
                "system.health" => Ok(health()),
                "system.describe" => Ok(json!({
                    "name": NAME, "version": VERSION, "language": LANGUAGE, "kind": "verification", "phase": 2,
                    "operations": OPERATIONS, "notes": "Phase 2: deterministic verification of calculations and equations; everything else is reported as not_checkable."
                })),
                "system.shutdown" => Ok(json!({"stopping": true})),
                "answer.verify" => verify::verify(&params).map_err(|m| EngineError { code: "invalid_request", message: m, retryable: false }),
                _ => Err(err("unsupported_operation", "Operation is not supported by this engine")),
            };
            let keep = op != "system.shutdown";
            (response(Some(&rid), result), keep)
        }
    }
}

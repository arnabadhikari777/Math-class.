//! A tiny framework-free request/response pair + CORS, safe errors and an in-memory rate limiter.
//! The Vercel wrappers translate to/from these, so all behaviour can be unit-tested without a server.
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Mutex;
use std::time::Instant;

use crate::config::Config;

#[derive(Debug, Clone, Default)]
pub struct Incoming {
    pub method: String,
    pub path: String,
    pub authorization: Option<String>,
    pub origin: Option<String>,
    pub worker_secret: Option<String>,
    pub client_ip: String,
    pub body: Vec<u8>,
}

#[derive(Debug, Clone)]
pub struct Outgoing {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: String,
}

impl Outgoing {
    pub fn json(status: u16, v: Value) -> Self {
        Outgoing {
            status,
            headers: vec![
                ("content-type".into(), "application/json; charset=utf-8".into()),
                ("cache-control".into(), "no-store".into()),
                ("x-content-type-options".into(), "nosniff".into()),
            ],
            body: v.to_string(),
        }
    }
    pub fn ok(data: Value) -> Self {
        Self::json(200, json!({"ok": true, "data": data}))
    }
    pub fn error(status: u16, code: &str, message: &str) -> Self {
        Self::json(status, json!({"ok": false, "error": code, "message": message}))
    }
    pub fn with_header(mut self, k: &str, v: &str) -> Self {
        self.headers.push((k.to_string(), v.to_string()));
        self
    }
    pub fn body_json(&self) -> Value {
        serde_json::from_str(&self.body).unwrap_or(Value::Null)
    }
}

/// Handles CORS. `Some(response)` means the request is already answered (preflight / forbidden origin).
/// Otherwise returns the headers to add to the final response.
pub fn cors(req: &Incoming, cfg: &Config) -> Result<Vec<(String, String)>, Outgoing> {
    let mut extra = vec![("vary".to_string(), "Origin".to_string())];
    if let Some(origin) = req.origin.as_deref().filter(|o| !o.is_empty()) {
        if !cfg.origin_allowed(origin) {
            return Err(Outgoing::error(403, "origin_not_allowed", "This origin is not allowed."));
        }
        extra.push(("access-control-allow-origin".into(), origin.to_string()));
        extra.push(("access-control-allow-methods".into(), "GET, POST, OPTIONS".into()));
        extra.push(("access-control-allow-headers".into(), "Authorization, Content-Type".into()));
        extra.push(("access-control-max-age".into(), "600".into()));
    }
    if req.method.eq_ignore_ascii_case("OPTIONS") {
        let mut o = Outgoing { status: 204, headers: vec![], body: String::new() };
        o.headers.extend(extra);
        return Err(o);
    }
    Ok(extra)
}

pub fn finish(mut out: Outgoing, extra: Vec<(String, String)>) -> Outgoing {
    out.headers.extend(extra);
    out
}

/// Per-key token bucket (per serverless instance - a brake against bursts and loops, documented in the README).
pub struct Limiter {
    per_min: f64,
    burst: f64,
    buckets: Mutex<HashMap<String, (f64, Instant)>>,
}

impl Limiter {
    pub fn new(per_minute: u32) -> Self {
        let burst = (per_minute as f64 / 4.0).max(10.0);
        Limiter { per_min: per_minute as f64, burst, buckets: Mutex::new(HashMap::new()) }
    }
    pub fn allow(&self, key: &str) -> bool {
        self.allow_at(key, Instant::now())
    }
    pub fn allow_at(&self, key: &str, now: Instant) -> bool {
        let mut m = self.buckets.lock().unwrap();
        if m.len() > 5000 {
            m.retain(|_, (_, t)| now.duration_since(*t).as_secs() < 120);
        }
        let e = m.entry(key.to_string()).or_insert((self.burst, now));
        let add = now.saturating_duration_since(e.1).as_secs_f64() * self.per_min / 60.0;
        e.0 = (e.0 + add).min(self.burst);
        e.1 = now;
        if e.0 < 1.0 {
            return false;
        }
        e.0 -= 1.0;
        true
    }
}

/// Parse a JSON body with a size cap. Empty body = `{}`.
pub fn parse_body<T: serde::de::DeserializeOwned>(req: &Incoming, cfg: &Config) -> Result<T, Outgoing> {
    if req.body.len() > cfg.max_body_bytes {
        return Err(Outgoing::error(413, "too_large", "The request is too large."));
    }
    let raw: &[u8] = if req.body.is_empty() { b"{}" } else { &req.body };
    serde_json::from_slice(raw).map_err(|_| Outgoing::error(400, "bad_request", "The request is invalid."))
}

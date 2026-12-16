//! Translation between the Vercel native Rust runtime (vercel_runtime 2.x) and the framework-free Incoming / Outgoing pair.
use http_body_util::{BodyExt, Limited};
use vercel_runtime::{Error, Request, Response, ResponseBody};

use crate::http::{Incoming, Outgoing};

/// Hard ceiling for reading a request body into memory (the per-endpoint limit, CHAT_STATUS_MAX_BODY_BYTES, is checked later).
pub const READ_CEILING: usize = 262_144;

fn header(req: &Request, name: &str) -> Option<String> {
    req.headers().get(name).and_then(|v| v.to_str().ok()).map(|s| s.to_string())
}

pub async fn incoming(req: Request) -> Incoming {
    let (parts, body) = req.into_parts();
    let bytes = match Limited::new(body, READ_CEILING).collect().await {
        Ok(c) => c.to_bytes().to_vec(),
        Err(_) => vec![0u8; READ_CEILING + 1], // too large (or broken): the endpoint answers 413
    };
    let get = |n: &str| parts.headers.get(n).and_then(|v| v.to_str().ok()).map(|s| s.to_string());
    let ip = get("x-forwarded-for").map(|v| v.split(',').next().unwrap_or("").trim().to_string()).unwrap_or_default();
    Incoming {
        method: parts.method.as_str().to_string(),
        path: parts.uri.path().to_string(),
        authorization: get("authorization"),
        origin: get("origin"),
        worker_secret: get("x-worker-secret"),
        client_ip: if ip.is_empty() { "unknown".into() } else { ip },
        body: bytes,
    }
}

pub fn outgoing(o: Outgoing) -> Result<Response<ResponseBody>, Error> {
    let mut b = Response::builder().status(o.status);
    for (k, v) in &o.headers {
        b = b.header(k.as_str(), v.as_str());
    }
    Ok(b.body(ResponseBody::from(o.body))?)
}

#[allow(dead_code)]
fn _unused(req: &Request) -> Option<String> {
    header(req, "x-unused")
}

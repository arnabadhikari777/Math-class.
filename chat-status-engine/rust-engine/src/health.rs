//! GET /api/health/rust - public, secret-free (booleans only).
use serde_json::json;
use std::time::Duration;

use crate::config::Config;
use crate::db;
use crate::http::{Incoming, Outgoing};

pub async fn check(req: &Incoming, cfg: &Config) -> Outgoing {
    let _ = req;
    let problems = cfg.validate();
    let mut mongo_ok = false;
    if cfg.enabled && problems.is_empty() {
        if let Ok(Ok(d)) = tokio::time::timeout(Duration::from_millis(cfg.mongo_timeout_ms + 2000), db::database(cfg)).await {
            mongo_ok = db::ensure_indexes(&d).await.is_ok();
        }
    }
    let healthy = !cfg.enabled || (problems.is_empty() && mongo_ok);
    let body = json!({"service": "chat-status-engine-rust", "time": chrono::Utc::now().to_rfc3339(), "enabled": cfg.enabled,
        "config_valid": problems.is_empty(), "mongo_ok": mongo_ok, "receipts_enabled": cfg.receipts_enabled,
        "notification_delivery_enabled": cfg.notification_enabled, "retry_enabled": cfg.retry_enabled});
    let mut out = Outgoing::json(if healthy { 200 } else { 503 }, json!({"ok": healthy, "data": body}));
    out.headers.push(("cache-control".into(), "no-store".into()));
    out
}

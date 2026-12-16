//! Runs in its own process so no database client is cached from an earlier test.
use std::collections::HashMap;
use std::time::Instant;

use chat_status_engine::config::Config;
use chat_status_engine::health;
use chat_status_engine::http::Incoming;

#[tokio::test]
async fn unreachable_database_gives_503_quickly_not_a_hang() {
    let mut m: HashMap<String, String> = HashMap::new();
    for (k, v) in [("CHAT_STATUS_ENABLED", "true"), ("CHAT_STATUS_JWT_SECRET", "0123456789abcdef0123456789abcdef-test"),
                   ("CHAT_STATUS_MONGODB_URI", "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=500"), ("CHAT_STATUS_MONGODB_TIMEOUT_MS", "500"),
                   ("CHAT_STATUS_CORS_ORIGINS", "https://mathclass.pythonanywhere.com")] {
        m.insert(k.into(), v.into());
    }
    let t = Instant::now();
    let out = health::check(&Incoming::default(), &Config::from_map(&m)).await;
    assert_eq!(out.status, 503);
    assert_eq!(out.body_json()["data"]["mongo_ok"], false);
    assert!(t.elapsed().as_secs() < 8, "must answer within the timeout, took {:?}", t.elapsed());
}

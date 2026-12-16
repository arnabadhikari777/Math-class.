//! Cross-project test: tokens signed by the REAL Math Class backend (Python) drive the Rust receipts + notification engine.
//! Needs CHAT_E2E_FIXTURE and CHAT_TEST_MONGO_URI (see go-engine/presence/e2e_test.go).
use std::collections::HashMap;

use chat_status_engine::config::Config;
use chat_status_engine::http::Incoming;
use chat_status_engine::{health, notifications, receipts};
use mongodb::bson::{doc, Document};
use mongodb::Client;
use serde_json::{json, Value};

fn req(path: &str, tok: &str, body: Value) -> Incoming {
    Incoming { method: "POST".into(), path: path.into(), authorization: Some(format!("Bearer {tok}")), origin: Some("https://mathclass.pythonanywhere.com".into()),
               client_ip: "1.1.1.1".into(), body: body.to_string().into_bytes(), ..Default::default() }
}

#[tokio::test]
async fn python_signed_tokens_work_end_to_end() {
    let (Ok(fx), Ok(uri)) = (std::env::var("CHAT_E2E_FIXTURE"), std::env::var("CHAT_TEST_MONGO_URI")) else {
        eprintln!("fixture / mongo not set - skipped");
        return;
    };
    let f: Value = serde_json::from_str(&std::fs::read_to_string(fx).unwrap()).unwrap();
    let s = |k: &str| f[k].as_str().unwrap().to_string();
    let name = format!("cse_e2e_rust_{}", std::process::id());
    let mut m: HashMap<String, String> = HashMap::new();
    for (k, v) in [("CHAT_STATUS_ENABLED", "true"), ("CHAT_STATUS_JWT_SECRET", &s("secret")), ("CHAT_STATUS_MONGODB_URI", &uri), ("CHAT_STATUS_DATABASE_NAME", &name),
                   ("CHAT_STATUS_CORS_ORIGINS", "https://mathclass.pythonanywhere.com"), ("CHAT_STATUS_RATE_LIMIT", "6000")] {
        m.insert(k.into(), v.into());
    }
    let cfg = Config::from_map(&m);
    assert!(cfg.validate().is_empty(), "{:?}", cfg.validate());
    let db = Client::with_uri_str(&uri).await.unwrap().database(&name);
    let mid = f["mid"].as_i64().unwrap();
    let post = |tok: String, evs: Vec<String>| req("/api/receipts/events", &tok, json!({"events": evs}));

    // Ana's app: "sent" (her own status token + the event token Flask returned with the message)
    let out = receipts::serve(post(s("ana_status_public"), vec![s("sent_event")]), &cfg, Some(db.clone())).await;
    assert_eq!(out.body_json()["data"]["results"][0]["receipt"]["status"], "sent", "{}", out.body);
    // Ana cannot use Bob's delivered/seen tokens through her own status token
    let out = receipts::serve(post(s("ana_status_public"), vec![s("seen_event")]), &cfg, Some(db.clone())).await;
    assert_eq!(out.body_json()["data"]["results"][0]["error"], "forbidden");
    // Bob's app: seen first, delivered second (out of order) -> ends at seen, never back to delivered
    let out = receipts::serve(post(s("bob_status"), vec![s("seen_event"), s("delivered_event")]), &cfg, Some(db.clone())).await;
    let r = out.body_json();
    assert_eq!(r["data"]["results"][0]["receipt"]["status"], "seen", "{}", out.body);
    assert_eq!(r["data"]["results"][1]["receipt"]["status"], "seen");
    assert_eq!(r["data"]["results"][1]["applied"], false);
    // Ana reads her receipt; Cy (a stranger) cannot
    let out = receipts::serve(req("/api/receipts/batch", &s("ana_status_public"), json!({"message_ids": [mid]})), &cfg, Some(db.clone())).await;
    assert_eq!(out.body_json()["data"]["receipts"][0]["status"], "seen");
    let out = receipts::serve(req("/api/receipts/batch", &s("cy_status"), json!({"message_ids": [mid]})), &cfg, Some(db.clone())).await;
    assert_eq!(out.body_json()["data"]["receipts"].as_array().unwrap().len(), 0);
    // read-only impersonation cannot write
    let out = receipts::serve(post(s("ana_status_readonly"), vec![s("sent_event")]), &cfg, Some(db.clone())).await;
    assert_eq!(out.status, 403);
    // the notify event from Math Class parses (title is the signed one) and only its sender may use it
    let c2 = {
        let mut m2 = m.clone();
        m2.insert("CHAT_NOTIFICATION_ENABLED".into(), "true".into());
        m2.insert("CHAT_VAPID_PUBLIC_KEY".into(), "x".repeat(10));
        m2.insert("CHAT_VAPID_PRIVATE_KEY".into(), "y".repeat(10));
        m2.insert("CHAT_VAPID_CLAIMS_EMAIL".into(), "a@b.c".into());
        m2.insert("CHAT_NOTIFICATION_WORKER_SECRET".into(), "w".repeat(40));
        Config::from_map(&m2)
    };
    let out = notifications::serve(req("/api/notifications/enqueue", &s("bob_status"), json!({"event": s("notify_event")})), &c2, Some(db.clone())).await;
    assert_eq!(out.status, 403, "Bob is not the sender of that message: {}", out.body);
    let out = notifications::serve(req("/api/notifications/enqueue", &s("ana_status_public"), json!({"event": s("notify_event")})), &c2, Some(db.clone())).await;
    assert_eq!(out.status, 200, "{}", out.body);
    assert_eq!(out.body_json()["data"]["queued"], 0, "Bob has no registered device yet -> nothing queued, and nothing 'sent'");
    let n = db.collection::<Document>("message_receipts").count_documents(doc! {"message_id": mid}).await.unwrap();
    assert_eq!(n, 1);
    db.drop().await.ok();
}

#[tokio::test]
async fn health_reports_mongo_and_config_without_secrets() {
    let Ok(uri) = std::env::var("CHAT_TEST_MONGO_URI") else { return };
    let mut m: HashMap<String, String> = HashMap::new();
    for (k, v) in [("CHAT_STATUS_ENABLED", "true"), ("CHAT_STATUS_JWT_SECRET", "0123456789abcdef0123456789abcdef-test"), ("CHAT_STATUS_MONGODB_URI", uri.as_str()),
                   ("CHAT_STATUS_DATABASE_NAME", "cse_health_rust"), ("CHAT_STATUS_CORS_ORIGINS", "https://mathclass.pythonanywhere.com")] {
        m.insert(k.into(), v.into());
    }
    let ok = health::check(&Incoming::default(), &Config::from_map(&m)).await;
    assert_eq!(ok.status, 200, "{}", ok.body);
    let b = ok.body_json();
    assert_eq!((b["data"]["mongo_ok"].clone(), b["data"]["config_valid"].clone()), (json!(true), json!(true)));
    assert!(!ok.body.contains("0123456789abcdef") && !ok.body.contains("mongodb://"), "health must never print secrets");
    // broken configuration: 503, says so, still prints no values
    m.insert("CHAT_STATUS_JWT_SECRET".into(), "short".into());
    let bad = health::check(&Incoming::default(), &Config::from_map(&m)).await;
    assert_eq!(bad.status, 503);
    assert_eq!(bad.body_json()["data"]["config_valid"], false);
}

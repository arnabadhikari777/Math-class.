//! Integration tests for receipts. They need a MongoDB-compatible server: set CHAT_TEST_MONGO_URI
//! (e.g. mongodb://127.0.0.1:27017). Without it every test is skipped. A throw-away database name is used and dropped.
use std::collections::HashMap;

use chat_status_engine::config::Config;
use chat_status_engine::http::Incoming;
use chat_status_engine::receipts::{self, event_from_claims, Event, ReceiptError, Status};
use jsonwebtoken::{encode, EncodingKey, Header};
use mongodb::bson::doc;
use mongodb::{Client, Database};
use serde_json::{json, Value};

const SECRET: &str = "0123456789abcdef0123456789abcdef-test";
const ORIGIN: &str = "https://math.example.com";

fn now() -> i64 {
    chrono::Utc::now().timestamp()
}

fn cfg(db_name: &str) -> Config {
    let mut m = HashMap::new();
    for (k, v) in [
        ("CHAT_STATUS_ENABLED", "true"),
        ("CHAT_STATUS_JWT_SECRET", SECRET),
        ("CHAT_STATUS_MONGODB_URI", "mongodb://127.0.0.1:27017"),
        ("CHAT_STATUS_DATABASE_NAME", db_name),
        ("CHAT_STATUS_CORS_ORIGINS", ORIGIN),
        ("CHAT_STATUS_RATE_LIMIT", "6000"),
    ] {
        m.insert(k.to_string(), v.to_string());
    }
    Config::from_map(&m)
}

fn sign(claims: Value) -> String {
    encode(&Header::default(), &claims, &EncodingKey::from_secret(SECRET.as_bytes())).unwrap()
}

fn status_token(sid: i64, ro: bool) -> String {
    sign(json!({"sid": sid, "ro": ro, "typ": "status", "iss": "arnab-math-class", "aud": "chat-status-engine", "iat": now(), "exp": now() + 300}))
}

fn event_claims(sid: i64, act: &str, mid: i64, snd: i64, rcp: i64, jti: &str) -> Value {
    json!({"sid": sid, "ro": false, "typ": "event", "act": act, "mid": mid, "cid": 5, "snd": snd, "rcp": rcp, "jti": jti,
           "iss": "arnab-math-class", "aud": "chat-status-engine", "iat": now(), "exp": now() + 300})
}

fn event_token(sid: i64, act: &str, mid: i64, snd: i64, rcp: i64, jti: &str) -> String {
    sign(event_claims(sid, act, mid, snd, rcp, jti))
}

async fn setup() -> Option<(Database, Config)> {
    let uri = std::env::var("CHAT_TEST_MONGO_URI").ok()?;
    let name = format!("cse_rust_test_{}", std::process::id() as u64 * 1000 + (now() as u64 % 1000) + rand_suffix());
    let client = Client::with_uri_str(&uri).await.expect("mongo connect");
    let db = client.database(&name);
    chat_status_engine::db::ensure_indexes(&db).await.expect("indexes");
    Some((db, cfg(&name)))
}

fn rand_suffix() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().subsec_nanos() as u64
}

fn ev(act: Status, mid: i64, jti: &str) -> Event {
    Event { status: act, actor: if act == Status::Sent { 1 } else { 2 }, message_id: mid, conversation_id: 5, sender_id: 1, recipient_id: 2, jti: jti.into(), exp: now() + 300 }
}

fn post(path: &str, token: Option<&str>, body: Value) -> Incoming {
    Incoming {
        method: "POST".into(),
        path: path.into(),
        authorization: token.map(|t| format!("Bearer {t}")),
        origin: Some(ORIGIN.into()),
        client_ip: "1.2.3.4".into(),
        body: body.to_string().into_bytes(),
        ..Default::default()
    }
}

macro_rules! need_db {
    () => {
        match setup().await {
            Some(x) => x,
            None => {
                eprintln!("CHAT_TEST_MONGO_URI not set - skipped");
                return;
            }
        }
    };
}

#[tokio::test]
async fn status_progresses_sent_delivered_seen() {
    let (db, _) = need_db!();
    let (r, applied) = receipts::apply(&db, &ev(Status::Sent, 100, "a1")).await.unwrap();
    assert!(applied && r.get_str("status").unwrap() == "sent" && r.get_i32("rank").unwrap() == 0);
    let (r, applied) = receipts::apply(&db, &ev(Status::Delivered, 100, "a2")).await.unwrap();
    assert!(applied && r.get_str("status").unwrap() == "delivered");
    let (r, applied) = receipts::apply(&db, &ev(Status::Seen, 100, "a3")).await.unwrap();
    assert!(applied && r.get_str("status").unwrap() == "seen");
    assert!(r.get("sent_at").is_some() && r.get("delivered_at").is_some() && r.get("seen_at").is_some());
    db.drop().await.ok();
}

#[tokio::test]
async fn never_moves_backwards_and_is_idempotent() {
    let (db, _) = need_db!();
    receipts::apply(&db, &ev(Status::Seen, 101, "b1")).await.unwrap();
    let (r, applied) = receipts::apply(&db, &ev(Status::Delivered, 101, "b2")).await.unwrap();
    assert!(!applied, "a late 'delivered' must not change a seen receipt");
    assert_eq!(r.get_str("status").unwrap(), "seen");
    let (r, applied) = receipts::apply(&db, &ev(Status::Sent, 101, "b3")).await.unwrap();
    assert!(!applied && r.get_str("status").unwrap() == "seen");
    assert!(r.get("sent_at").is_some() && r.get("delivered_at").is_some(), "earlier timestamps are back-filled, never left empty");
    // same event again (replay) and the same transition with a new id
    let (_, a1) = receipts::apply(&db, &ev(Status::Seen, 101, "b1")).await.unwrap();
    let (_, a2) = receipts::apply(&db, &ev(Status::Seen, 101, "b4")).await.unwrap();
    assert!(!a1 && !a2);
    let n = db.collection::<mongodb::bson::Document>("message_receipts").count_documents(doc! {"message_id": 101}).await.unwrap();
    assert_eq!(n, 1, "exactly one receipt record per message");
    db.drop().await.ok();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn concurrent_events_never_duplicate_or_regress() {
    let (db, _) = need_db!();
    let mut tasks = vec![];
    for i in 0..24 {
        let db = db.clone();
        tasks.push(tokio::spawn(async move {
            let st = [Status::Sent, Status::Delivered, Status::Seen][i % 3];
            receipts::apply(&db, &ev(st, 102, &format!("c{i}"))).await
        }));
    }
    for t in tasks {
        t.await.unwrap().unwrap();
    }
    let c = db.collection::<mongodb::bson::Document>("message_receipts");
    assert_eq!(c.count_documents(doc! {"message_id": 102}).await.unwrap(), 1);
    let r = c.find_one(doc! {"message_id": 102}).await.unwrap().unwrap();
    assert_eq!(r.get_str("status").unwrap(), "seen");
    assert!(r.get("sent_at").is_some() && r.get("delivered_at").is_some());
    db.drop().await.ok();
}

#[tokio::test]
async fn mismatched_conversation_or_people_is_a_conflict() {
    let (db, _) = need_db!();
    receipts::apply(&db, &ev(Status::Sent, 103, "d1")).await.unwrap();
    let mut other = ev(Status::Delivered, 103, "d2");
    other.recipient_id = 9;
    other.actor = 9;
    assert_eq!(receipts::apply(&db, &other).await.unwrap_err(), ReceiptError::Conflict);
    let mut other = ev(Status::Delivered, 103, "d3");
    other.conversation_id = 77;
    assert_eq!(receipts::apply(&db, &other).await.unwrap_err(), ReceiptError::Conflict);
    db.drop().await.ok();
}

#[test]
fn claims_enforce_who_may_do_what() {
    use chat_status_engine::auth::Claims;
    let mk = |sid, act: &str| Claims { sid, ro: false, typ: "event".into(), act: Some(act.into()), mid: Some(1), cid: Some(2), snd: Some(10), rcp: Some(20), jti: Some("j".into()), nm: None, exp: 0, iat: 0 };
    assert!(event_from_claims(&mk(10, "sent")).is_ok());
    assert!(event_from_claims(&mk(20, "delivered")).is_ok());
    assert!(event_from_claims(&mk(20, "seen")).is_ok());
    assert_eq!(event_from_claims(&mk(20, "sent")).unwrap_err(), ReceiptError::Forbidden, "recipient cannot claim 'sent'");
    assert_eq!(event_from_claims(&mk(10, "delivered")).unwrap_err(), ReceiptError::Forbidden, "sender cannot claim 'delivered'");
    assert_eq!(event_from_claims(&mk(10, "seen")).unwrap_err(), ReceiptError::Forbidden, "sender cannot claim 'seen'");
    assert_eq!(event_from_claims(&mk(30, "seen")).unwrap_err(), ReceiptError::Forbidden, "a third student cannot do anything");
    assert_eq!(event_from_claims(&mk(10, "bogus")).unwrap_err(), ReceiptError::Invalid);
    let mut ro = mk(20, "seen");
    ro.ro = true;
    assert_eq!(event_from_claims(&ro).unwrap_err(), ReceiptError::Invalid);
    let mut same = mk(10, "sent");
    same.rcp = Some(10);
    assert_eq!(event_from_claims(&same).unwrap_err(), ReceiptError::Invalid);
}

#[tokio::test]
async fn http_events_flow_batch_privacy_and_errors() {
    let (db, cfg) = need_db!();
    // sender reports "sent", recipient reports "delivered" then "seen"
    let out = receipts::serve(post("/api/receipts/events", Some(&status_token(1, false)), json!({"events": [event_token(1, "sent", 200, 1, 2, "h1")]})), &cfg, Some(db.clone())).await;
    assert_eq!(out.status, 200, "{}", out.body);
    assert_eq!(out.body_json()["data"]["results"][0]["receipt"]["status"], "sent");
    assert!(out.headers.iter().any(|(k, v)| k == "access-control-allow-origin" && v == ORIGIN));
    let out = receipts::serve(post("/api/receipts/events", Some(&status_token(2, false)),
        json!({"events": [event_token(2, "delivered", 200, 1, 2, "h2"), event_token(2, "seen", 200, 1, 2, "h3")]})), &cfg, Some(db.clone())).await;
    assert_eq!(out.body_json()["data"]["results"][1]["receipt"]["status"], "seen");

    // sender (1) and recipient (2) can read it; a stranger (3) sees nothing
    for (sid, expect) in [(1, 1), (2, 1), (3, 0)] {
        let out = receipts::serve(post("/api/receipts/batch", Some(&status_token(sid, false)), json!({"message_ids": [200, 201, -1]})), &cfg, Some(db.clone())).await;
        assert_eq!(out.body_json()["data"]["receipts"].as_array().unwrap().len(), expect, "viewer {sid}");
    }
    // sender tries to mark delivered/seen: refused per event, nothing changes
    let out = receipts::serve(post("/api/receipts/events", Some(&status_token(1, false)),
        json!({"events": [event_token(1, "seen", 201, 1, 2, "h4")]})), &cfg, Some(db.clone())).await;
    assert_eq!(out.body_json()["data"]["results"][0]["error"], "forbidden");
    // an event token belonging to another student cannot be replayed through my status token
    let out = receipts::serve(post("/api/receipts/events", Some(&status_token(1, false)),
        json!({"events": [event_token(2, "seen", 200, 1, 2, "h5")]})), &cfg, Some(db.clone())).await;
    assert_eq!(out.body_json()["data"]["results"][0]["error"], "forbidden");
    // read-only impersonation can read but never write
    let out = receipts::serve(post("/api/receipts/events", Some(&status_token(2, true)),
        json!({"events": [event_token(2, "seen", 200, 1, 2, "h6")]})), &cfg, Some(db.clone())).await;
    assert_eq!((out.status, out.body_json()["error"].clone()), (403, json!("readonly")));
    // a status token is not an event token and vice versa
    let out = receipts::serve(post("/api/receipts/events", Some(&status_token(2, false)), json!({"events": [status_token(2, false)]})), &cfg, Some(db.clone())).await;
    assert_eq!(out.body_json()["data"]["results"][0]["error"], "invalid_event");
    let out = receipts::serve(post("/api/receipts/batch", Some(&event_token(2, "seen", 200, 1, 2, "h7")), json!({"message_ids": [200]})), &cfg, Some(db.clone())).await;
    assert_eq!(out.status, 401);
    // no token / expired / token in the query string / limits / foreign origin / preflight
    assert_eq!(receipts::serve(post("/api/receipts/batch", None, json!({})), &cfg, Some(db.clone())).await.status, 401);
    let expired = sign(json!({"sid": 1, "typ": "status", "iss": "arnab-math-class", "aud": "chat-status-engine", "iat": now() - 900, "exp": now() - 600}));
    let out = receipts::serve(post("/api/receipts/batch", Some(&expired), json!({})), &cfg, Some(db.clone())).await;
    assert_eq!((out.status, out.body_json()["error"].clone()), (401, json!("token_expired")));
    let mut q = post("/api/receipts/batch?token=abc", None, json!({}));
    q.path = format!("/api/receipts/batch?token={}", status_token(1, false));
    assert_eq!(receipts::serve(q, &cfg, Some(db.clone())).await.status, 401);
    let many: Vec<String> = (0..51).map(|i| event_token(2, "seen", 300 + i, 1, 2, &format!("m{i}"))).collect();
    let out = receipts::serve(post("/api/receipts/events", Some(&status_token(2, false)), json!({"events": many})), &cfg, Some(db.clone())).await;
    assert_eq!(out.status, 400);
    let mut big = post("/api/receipts/events", Some(&status_token(2, false)), json!({}));
    big.body = vec![b'x'; 100_000];
    assert_eq!(receipts::serve(big, &cfg, Some(db.clone())).await.status, 413);
    let mut foreign = post("/api/receipts/batch", Some(&status_token(1, false)), json!({}));
    foreign.origin = Some("https://evil.example".into());
    let out = receipts::serve(foreign, &cfg, Some(db.clone())).await;
    assert_eq!(out.status, 403);
    assert!(!out.headers.iter().any(|(k, _)| k == "access-control-allow-origin"));
    let mut pre = post("/api/receipts/events", None, json!({}));
    pre.method = "OPTIONS".into();
    assert_eq!(receipts::serve(pre, &cfg, Some(db.clone())).await.status, 204);
    db.drop().await.ok();
}

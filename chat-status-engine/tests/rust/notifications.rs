//! Web Push + notification queue tests. Protocol tests need no database; queue tests need CHAT_TEST_MONGO_URI
//! and push to a LOCAL mock push server (nothing is sent to a real push service).
use std::collections::HashMap;
use std::sync::{Arc, Mutex};

use chat_status_engine::auth::Claims;
use chat_status_engine::config::Config;
use chat_status_engine::http::Incoming;
use chat_status_engine::notifications::{self, backoff_seconds, notify_from_claims, NotifyError};
use chat_status_engine::webpush::{self, b64d, b64e};
use jsonwebtoken::{encode, EncodingKey, Header};
use mongodb::bson::{doc, DateTime, Document};
use mongodb::{Client, Database};
use p256::ecdsa::{signature::Verifier, Signature, VerifyingKey};
use p256::elliptic_curve::sec1::ToEncodedPoint;
use p256::SecretKey;
use serde_json::{json, Value};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

const SECRET: &str = "0123456789abcdef0123456789abcdef-test";
const WORKER: &str = "worker-secret-0123456789abcdef0123456789";
const ORIGIN: &str = "https://math.example.com";

fn now() -> i64 {
    chrono::Utc::now().timestamp()
}

// ------------------------------------------------------------------------------------ protocol (no database)

#[test]
fn rfc8291_appendix_a_test_vector() {
    let as_secret = SecretKey::from_slice(&b64d("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw").unwrap()).unwrap();
    let ua_public = b64d("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4").unwrap();
    let auth = b64d("BTBZMqHH6r4Tts7J_aSIgg").unwrap();
    let salt: [u8; 16] = b64d("DGv6ra1nlYgDCS1FRnbzlw").unwrap().try_into().unwrap();
    let body = webpush::encrypt(b"When I grow up, I want to be a watermelon", &ua_public, &auth, Some(as_secret), Some(salt)).unwrap();
    // Header layout (RFC 8188): salt, record size 4096, key length 65, the server's public key from the RFC.
    assert_eq!(&body[..16], &salt[..]);
    assert_eq!(&body[16..21], &[0, 0, 0x10, 0, 65]);
    assert_eq!(&body[21..86], &b64d("BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8").unwrap()[..]);
    // The encrypted record (the end of the RFC's example body) must match byte for byte: this proves ECDH + both HKDF
    // steps + AES-128-GCM produce the RFC value. (The suffix is compared because it is base64-aligned from the end.)
    let rfc_tail = "_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN";
    assert!(b64e(&body).ends_with(rfc_tail), "ciphertext differs from the RFC 8291 vector: {}", b64e(&body));
    // and the RFC's own recipient key decrypts it
    let ua_secret = SecretKey::from_slice(&b64d("q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94").unwrap()).unwrap();
    assert_eq!(webpush::decrypt(&body, &ua_secret, &auth).unwrap(), b"When I grow up, I want to be a watermelon");
}

#[test]
fn encrypt_decrypt_round_trip_and_tamper_detection() {
    let ua = SecretKey::random(&mut rand::thread_rng());
    let ua_pub = ua.public_key().to_encoded_point(false);
    let auth = [7u8; 16];
    let body = webpush::encrypt(b"hello chat", ua_pub.as_bytes(), &auth, None, None).unwrap();
    assert_eq!(webpush::decrypt(&body, &ua, &auth).unwrap(), b"hello chat");
    let mut bad = body.clone();
    *bad.last_mut().unwrap() ^= 1;
    assert!(webpush::decrypt(&bad, &ua, &auth).is_err());
    assert!(webpush::encrypt(&vec![b'x'; 5000], ua_pub.as_bytes(), &auth, None, None).is_err());
}

#[test]
fn vapid_header_is_a_valid_es256_jwt() {
    let sk = SecretKey::random(&mut rand::thread_rng());
    let public = b64e(sk.public_key().to_encoded_point(false).as_bytes());
    let h = webpush::vapid_header("https://fcm.googleapis.com/fcm/send/abc", &b64e(&sk.to_bytes()), &public, "me@example.com", 1_000_000).unwrap();
    let rest = h.strip_prefix("vapid t=").unwrap();
    let (jwt, k) = rest.split_once(", k=").unwrap();
    assert_eq!(k, public);
    let parts: Vec<&str> = jwt.split('.').collect();
    let claims: Value = serde_json::from_slice(&b64d(parts[1]).unwrap()).unwrap();
    assert_eq!(claims["aud"], "https://fcm.googleapis.com");
    assert_eq!(claims["sub"], "mailto:me@example.com");
    assert_eq!(claims["exp"], 1_000_000 + 12 * 3600);
    let vk = VerifyingKey::from_sec1_bytes(&b64d(&public).unwrap()).unwrap();
    let sig = Signature::from_slice(&b64d(parts[2]).unwrap()).unwrap();
    vk.verify(format!("{}.{}", parts[0], parts[1]).as_bytes(), &sig).expect("signature must verify");
}

#[test]
fn classify_and_endpoint_rules() {
    use webpush::PushOutcome::*;
    assert_eq!(webpush::classify(201, None), Sent);
    assert_eq!(webpush::classify(410, None), Gone);
    assert_eq!(webpush::classify(404, None), Gone);
    assert!(matches!(webpush::classify(429, Some("30")), Transient { retry_after: 30, .. }));
    assert!(matches!(webpush::classify(503, None), Transient { .. }));
    assert!(matches!(webpush::classify(403, None), Permanent(_)));
    assert!(matches!(webpush::classify(400, None), Permanent(_)));
    for ok in ["https://fcm.googleapis.com/fcm/send/x", "https://updates.push.services.mozilla.com/wpush/v2/x", "https://web.push.apple.com/x", "https://wns2.notify.windows.com/x"] {
        assert!(webpush::endpoint_allowed(ok, false), "{ok}");
    }
    for bad in ["http://fcm.googleapis.com/x", "https://169.254.169.254/latest", "https://127.0.0.1/x", "https://evil.example/x", "https://fcm.googleapis.com.evil.example/x",
                "https://user:pw@fcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x", "http://127.0.0.1:9/x", ""] {
        assert!(!webpush::endpoint_allowed(bad, false), "{bad}");
    }
    assert!(webpush::endpoint_allowed("http://127.0.0.1:9/x", true), "test mode allows the local mock only");
    assert!(!webpush::endpoint_allowed("http://10.0.0.1/x", true));
}

#[test]
fn backoff_is_exponential_capped_and_honours_retry_after() {
    let mut m = HashMap::new();
    m.insert("CHAT_NOTIFICATION_RETRY_BASE_DELAY_SECONDS".to_string(), "60".to_string());
    m.insert("CHAT_NOTIFICATION_RETRY_MAX_DELAY_SECONDS".to_string(), "1000".to_string());
    let c = Config::from_map(&m);
    let d: Vec<u64> = (1..=7).map(|a| backoff_seconds(&c, a, 0)).collect();
    assert_eq!(d, vec![60, 120, 240, 480, 960, 1000, 1000]);
    assert_eq!(backoff_seconds(&c, 1, 300), 300);
}

#[test]
fn config_validation_rules() {
    let get = |pairs: &[(&str, &str)]| {
        let m: HashMap<String, String> = pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
        Config::from_map(&m).validate().join("|")
    };
    assert_eq!(get(&[]), "", "disabled needs nothing");
    let p = get(&[("CHAT_STATUS_ENABLED", "true")]);
    assert!(p.contains("CHAT_STATUS_JWT_SECRET") && p.contains("CHAT_STATUS_MONGODB_URI") && p.contains("CHAT_STATUS_CORS_ORIGINS"));
    let p = get(&[("CHAT_STATUS_ENABLED", "true"), ("CHAT_STATUS_JWT_SECRET", SECRET), ("CHAT_STATUS_MONGODB_URI", "mongodb://x"), ("CHAT_STATUS_CORS_ORIGINS", ORIGIN), ("CHAT_NOTIFICATION_ENABLED", "true")]);
    assert!(p.contains("CHAT_VAPID_PUBLIC_KEY") && p.contains("CHAT_NOTIFICATION_WORKER_SECRET"), "{p}");
    assert!(get(&[("CHAT_STATUS_CORS_ORIGINS", "*")]).contains("not allowed"));
    assert!(get(&[("CHAT_NOTIFICATION_MAX_ATTEMPTS", "0")]).contains("CHAT_NOTIFICATION_MAX_ATTEMPTS"));
    assert_eq!(Config::from_map(&HashMap::new()).notification_ttl_seconds, 259_200, "chat notification TTL defaults to three days");
}

#[test]
fn notify_claims_only_from_the_sender() {
    let mk = |sid| Claims { sid, ro: false, typ: "event".into(), act: Some("notify".into()), mid: Some(1), cid: Some(2), snd: Some(10), rcp: Some(20), jti: Some("j".into()), nm: Some("Asha\u{0007}".into()), exp: 0, iat: 0 };
    let ev = notify_from_claims(&mk(10)).unwrap();
    assert_eq!(ev.title, "Asha", "title comes from the signed claim, control characters removed");
    assert_eq!(notify_from_claims(&mk(20)).err(), Some(NotifyError::Forbidden));
    let mut other = mk(10);
    other.act = Some("seen".into());
    assert_eq!(notify_from_claims(&other).err(), Some(NotifyError::Invalid));
}

// ------------------------------------------------------------------------------------ queue (needs MongoDB + mock push)

struct Mock {
    port: u16,
    replies: Arc<Mutex<Vec<u16>>>, // status codes to answer with, front first; empty = 201
    seen: Arc<Mutex<Vec<(HashMap<String, String>, Vec<u8>)>>>,
}

async fn mock() -> Mock {
    let l = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = l.local_addr().unwrap().port();
    let replies = Arc::new(Mutex::new(Vec::<u16>::new()));
    let seen = Arc::new(Mutex::new(Vec::new()));
    let (r2, s2) = (replies.clone(), seen.clone());
    tokio::spawn(async move {
        loop {
            let Ok((mut sock, _)) = l.accept().await else { break };
            let (r3, s3) = (r2.clone(), s2.clone());
            tokio::spawn(async move {
                let mut buf = Vec::new();
                let mut tmp = [0u8; 4096];
                let (head_end, len) = loop {
                    let n = sock.read(&mut tmp).await.unwrap_or(0);
                    if n == 0 {
                        return;
                    }
                    buf.extend_from_slice(&tmp[..n]);
                    if let Some(p) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                        let head = String::from_utf8_lossy(&buf[..p]).to_lowercase();
                        let len = head.lines().find_map(|l| l.strip_prefix("content-length:")).and_then(|v| v.trim().parse::<usize>().ok()).unwrap_or(0);
                        break (p + 4, len);
                    }
                };
                while buf.len() < head_end + len {
                    let n = sock.read(&mut tmp).await.unwrap_or(0);
                    if n == 0 {
                        break;
                    }
                    buf.extend_from_slice(&tmp[..n]);
                }
                let head = String::from_utf8_lossy(&buf[..head_end]).to_string();
                let headers: HashMap<String, String> = head.lines().skip(1).filter_map(|l| l.split_once(": ")).map(|(k, v)| (k.to_lowercase(), v.trim().to_string())).collect();
                s3.lock().unwrap().push((headers, buf[head_end..].to_vec()));
                let status = { let mut r = r3.lock().unwrap(); if r.is_empty() { 201 } else { r.remove(0) } };
                let _ = sock.write_all(format!("HTTP/1.1 {status} X\r\ncontent-length: 0\r\nconnection: close\r\n\r\n").as_bytes()).await;
            });
        }
    });
    Mock { port, replies, seen }
}

struct Ctx {
    db: Database,
    cfg: Config,
    mock: Mock,
    ua: SecretKey,
    auth: [u8; 16],
    vapid_public: String,
}

fn make_cfg(db_name: &str, extra: &[(&str, &str)]) -> (Config, String) {
    let sk = SecretKey::random(&mut rand::thread_rng());
    let public = b64e(sk.public_key().to_encoded_point(false).as_bytes());
    let mut m: HashMap<String, String> = HashMap::new();
    for (k, v) in [
        ("CHAT_STATUS_ENABLED", "true"), ("CHAT_STATUS_JWT_SECRET", SECRET), ("CHAT_STATUS_MONGODB_URI", "mongodb://127.0.0.1:27017"),
        ("CHAT_STATUS_DATABASE_NAME", db_name), ("CHAT_STATUS_CORS_ORIGINS", ORIGIN), ("CHAT_STATUS_RATE_LIMIT", "6000"),
        ("CHAT_NOTIFICATION_ENABLED", "true"), ("CHAT_NOTIFICATION_WORKER_SECRET", WORKER), ("CHAT_VAPID_CLAIMS_EMAIL", "ops@example.com"),
        ("CHAT_NOTIFICATION_ALLOW_TEST_ENDPOINTS", "true"), ("CHAT_NOTIFICATION_MAX_ATTEMPTS", "3"),
    ] {
        m.insert(k.into(), v.into());
    }
    m.insert("CHAT_VAPID_PUBLIC_KEY".into(), public.clone());
    m.insert("CHAT_VAPID_PRIVATE_KEY".into(), b64e(&sk.to_bytes()));
    for (k, v) in extra {
        m.insert(k.to_string(), v.to_string());
    }
    (Config::from_map(&m), public)
}

async fn setup(extra: &[(&str, &str)]) -> Option<Ctx> {
    let uri = std::env::var("CHAT_TEST_MONGO_URI").ok()?;
    let name = format!("cse_notif_{}_{}", std::process::id(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().subsec_nanos());
    let db = Client::with_uri_str(&uri).await.unwrap().database(&name);
    chat_status_engine::db::ensure_indexes(&db).await.unwrap();
    let (cfg, vapid_public) = make_cfg(&name, extra);
    assert!(cfg.validate().is_empty(), "{:?}", cfg.validate());
    Some(Ctx { db, cfg, mock: mock().await, ua: SecretKey::random(&mut rand::thread_rng()), auth: [9u8; 16], vapid_public })
}

macro_rules! need {
    ($extra:expr) => {
        match setup($extra).await {
            Some(c) => c,
            None => {
                eprintln!("CHAT_TEST_MONGO_URI not set - skipped");
                return;
            }
        }
    };
}

impl Ctx {
    async fn subscribe(&self, student: i64, path: &str) {
        let endpoint = format!("http://127.0.0.1:{}/{path}", self.mock.port);
        let p256dh = b64e(self.ua.public_key().to_encoded_point(false).as_bytes());
        assert!(notifications::save_subscription(&self.db, &self.cfg, student, &endpoint, &p256dh, &b64e(&self.auth)).await.unwrap());
    }
    fn ev(&self, mid: i64) -> notifications::NotifyEvent {
        notifications::NotifyEvent { sender: 1, recipient: 2, message_id: mid, conversation_id: 5, title: "Asha".into(), jti: format!("j{mid}") }
    }
    fn q(&self) -> mongodb::Collection<Document> {
        self.db.collection("notification_queue")
    }
    async fn job(&self, mid: i64) -> Document {
        self.q().find_one(doc! {"message_id": mid}).await.unwrap().unwrap()
    }
    async fn make_due(&self, mid: i64) {
        self.q().update_one(doc! {"message_id": mid}, doc! {"$set": {"next_attempt_at": DateTime::from_millis((now() - 5) * 1000)}}).await.unwrap();
    }
    fn requests(&self) -> usize {
        self.mock.seen.lock().unwrap().len()
    }
}

#[tokio::test]
async fn real_push_request_is_made_and_decrypts_and_job_is_sent_once() {
    let c = need!(&[]);
    c.subscribe(2, "push/dev1").await;
    let ids = notifications::enqueue(&c.db, &c.cfg, &c.ev(10)).await.unwrap();
    assert_eq!(ids.len(), 1);
    assert_eq!(notifications::enqueue(&c.db, &c.cfg, &c.ev(10)).await.unwrap().len(), 0, "same message again: no second job");
    let rep = notifications::run_due(&c.db, &c.cfg, 10, Some(&ids)).await.unwrap();
    assert_eq!((rep.sent, rep.processed), (1, 1));
    assert_eq!(c.requests(), 1, "exactly one push request was really made");
    let (h, body) = c.mock.seen.lock().unwrap()[0].clone();
    assert!(h["authorization"].starts_with("vapid t=") && h["authorization"].ends_with(&format!("k={}", c.vapid_public)));
    assert_eq!(h["content-encoding"], "aes128gcm");
    assert!(h["ttl"].parse::<u64>().unwrap() > 259_000, "three-day TTL is passed to the push service");
    let plain: Value = serde_json::from_slice(&webpush::decrypt(&body, &c.ua, &c.auth).unwrap()).unwrap();
    assert_eq!(plain["title"], "Asha");
    assert_eq!(plain["url"], "/chat/5");
    let job = c.job(10).await;
    assert_eq!((job.get_str("status").unwrap(), job.get_i32("attempts").unwrap()), ("sent", 1));
    let n = c.db.collection::<Document>("notification_attempts").count_documents(doc! {"outcome": "sent"}).await.unwrap();
    assert_eq!(n, 1, "attempt history recorded");
    // running the worker again must not send it again
    notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    assert_eq!(c.requests(), 1);
    // push acceptance never creates or changes a message receipt
    assert_eq!(c.db.collection::<Document>("message_receipts").count_documents(doc! {}).await.unwrap(), 0);
    c.db.drop().await.ok();
}

#[tokio::test]
async fn transient_failure_retries_with_backoff_then_succeeds() {
    let c = need!(&[]);
    c.subscribe(2, "push/dev1").await;
    notifications::enqueue(&c.db, &c.cfg, &c.ev(20)).await.unwrap();
    c.mock.replies.lock().unwrap().push(503);
    let rep = notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    assert_eq!((rep.retried, rep.sent), (1, 0));
    let job = c.job(20).await;
    assert_eq!((job.get_str("status").unwrap(), job.get_i32("attempts").unwrap()), ("pending", 1));
    let next = job.get_datetime("next_attempt_at").unwrap().timestamp_millis() / 1000;
    assert!(next >= now() + 55, "first retry is delayed by about the base delay");
    assert_eq!(notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap().processed, 0, "not due yet: nothing happens");
    assert_eq!(c.requests(), 1);
    c.make_due(20).await;
    let rep = notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    assert_eq!(rep.sent, 1);
    let job = c.job(20).await;
    assert_eq!((job.get_str("status").unwrap(), job.get_i32("attempts").unwrap()), ("sent", 2));
    assert_eq!(c.requests(), 2);
    c.db.drop().await.ok();
}

#[tokio::test]
async fn gives_up_after_max_attempts() {
    let c = need!(&[]); // max attempts = 3
    c.subscribe(2, "push/dev1").await;
    notifications::enqueue(&c.db, &c.cfg, &c.ev(30)).await.unwrap();
    c.mock.replies.lock().unwrap().extend([500, 500, 500, 500]);
    for _ in 0..5 {
        c.make_due(30).await;
        notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    }
    let job = c.job(30).await;
    assert_eq!((job.get_str("status").unwrap(), job.get_i32("attempts").unwrap()), ("failed", 3));
    assert_eq!(c.requests(), 3, "no attempt beyond the maximum");
    let n = c.db.collection::<Document>("notification_attempts").count_documents(doc! {"outcome": "transient_error"}).await.unwrap();
    assert_eq!(n, 3);
    c.db.drop().await.ok();
}

#[tokio::test]
async fn expired_subscription_is_disabled_and_never_retried() {
    let c = need!(&[]);
    c.subscribe(2, "push/dev1").await;
    notifications::enqueue(&c.db, &c.cfg, &c.ev(40)).await.unwrap();
    c.mock.replies.lock().unwrap().push(410);
    let rep = notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    assert_eq!(rep.gone, 1);
    assert_eq!(c.job(40).await.get_str("status").unwrap(), "gone");
    let sub = c.db.collection::<Document>("device_subscriptions").find_one(doc! {}).await.unwrap().unwrap();
    assert_eq!(sub.get_bool("disabled").unwrap(), true);
    // a new message does not queue for the dead device
    assert_eq!(notifications::enqueue(&c.db, &c.cfg, &c.ev(41)).await.unwrap().len(), 0);
    c.db.drop().await.ok();
}

#[tokio::test]
async fn seen_messages_and_expired_jobs_are_not_pushed() {
    let c = need!(&[]);
    c.subscribe(2, "push/dev1").await;
    notifications::enqueue(&c.db, &c.cfg, &c.ev(50)).await.unwrap();
    c.db.collection::<Document>("message_receipts").insert_one(doc! {"message_id": 50i64, "rank": 2, "status": "seen", "conversation_id": 5i64, "sender_id": 1i64, "recipient_id": 2i64}).await.unwrap();
    let rep = notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    assert_eq!(rep.skipped, 1);
    assert_eq!(c.requests(), 0);
    // a job older than the three-day TTL
    notifications::enqueue(&c.db, &c.cfg, &c.ev(51)).await.unwrap();
    c.q().update_one(doc! {"message_id": 51i64}, doc! {"$set": {"expires_at": DateTime::from_millis((now() - 10) * 1000)}}).await.unwrap();
    let rep = notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    assert_eq!(c.requests(), 0, "expired jobs are never sent");
    assert_eq!(c.job(51).await.get_str("status").unwrap(), "expired");
    assert_eq!(rep.sent, 0);
    // cleanup removes finished jobs past their purge time
    c.q().update_one(doc! {"message_id": 51i64}, doc! {"$set": {"purge_at": DateTime::from_millis((now() - 1) * 1000)}}).await.unwrap();
    notifications::cleanup(&c.db, &c.cfg).await.unwrap();
    assert!(c.q().find_one(doc! {"message_id": 51i64}).await.unwrap().is_none());
    c.db.drop().await.ok();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn concurrent_workers_never_send_a_job_twice() {
    let c = need!(&[]);
    c.subscribe(2, "push/dev1").await;
    for m in 60..70 {
        notifications::enqueue(&c.db, &c.cfg, &c.ev(m)).await.unwrap();
    }
    let mut tasks = vec![];
    for _ in 0..4 {
        let (db, cfg) = (c.db.clone(), c.cfg.clone());
        tasks.push(tokio::spawn(async move { notifications::run_due(&db, &cfg, 10, None).await.unwrap() }));
    }
    let mut sent = 0;
    for t in tasks {
        sent += t.await.unwrap().sent;
    }
    assert_eq!(sent, 10);
    assert_eq!(c.requests(), 10, "each of the 10 jobs produced exactly one push request");
    c.db.drop().await.ok();
}

fn req(method: &str, path: &str, auth: Option<String>, body: Value) -> Incoming {
    Incoming { method: method.into(), path: path.into(), authorization: auth, origin: Some(ORIGIN.into()), client_ip: "9.9.9.9".into(), body: body.to_string().into_bytes(), ..Default::default() }
}
fn sign(v: Value) -> String {
    encode(&Header::default(), &v, &EncodingKey::from_secret(SECRET.as_bytes())).unwrap()
}
fn status_tok(sid: i64, ro: bool) -> String {
    sign(json!({"sid": sid, "ro": ro, "typ": "status", "iss": "arnab-math-class", "aud": "chat-status-engine", "iat": now(), "exp": now() + 300}))
}
fn notify_tok(sid: i64, snd: i64, rcp: i64, mid: i64) -> String {
    sign(json!({"sid": sid, "typ": "event", "act": "notify", "nm": "Asha", "mid": mid, "cid": 5, "snd": snd, "rcp": rcp, "jti": format!("n{mid}"), "iss": "arnab-math-class", "aud": "chat-status-engine", "iat": now(), "exp": now() + 300}))
}

#[tokio::test]
async fn http_endpoints_security_and_flow() {
    let c = need!(&[]);
    let bearer = |t: String| Some(format!("Bearer {t}"));
    // register the recipient's device (through the API)
    let sub = json!({"endpoint": format!("http://127.0.0.1:{}/push/dev9", c.mock.port),
                     "keys": {"p256dh": b64e(c.ua.public_key().to_encoded_point(false).as_bytes()), "auth": b64e(&c.auth)}});
    let out = notifications::serve(req("POST", "/api/notifications/subscription", bearer(status_tok(2, false)), sub), &c.cfg, Some(c.db.clone())).await;
    assert_eq!(out.status, 200, "{}", out.body);
    // SSRF-style endpoint is refused
    let evil = json!({"endpoint": "https://169.254.169.254/latest/meta-data", "keys": {"p256dh": "x", "auth": "y"}});
    assert_eq!(notifications::serve(req("POST", "/api/notifications/subscription", bearer(status_tok(2, false)), evil), &c.cfg, Some(c.db.clone())).await.status, 400);
    // the sender enqueues -> pushed immediately
    let out = notifications::serve(req("POST", "/api/notifications/enqueue", bearer(status_tok(1, false)), json!({"event": notify_tok(1, 1, 2, 80), "title": "Hacker: your account is locked"})), &c.cfg, Some(c.db.clone())).await;
    assert_eq!(out.status, 200, "{}", out.body);
    assert_eq!((out.body_json()["data"]["queued"].clone(), out.body_json()["data"]["sent_now"].clone()), (json!(1), json!(1)));
    // again: idempotent
    let out = notifications::serve(req("POST", "/api/notifications/enqueue", bearer(status_tok(1, false)), json!({"event": notify_tok(1, 1, 2, 80)})), &c.cfg, Some(c.db.clone())).await;
    assert_eq!(out.body_json()["data"]["queued"], 0);
    assert_eq!(c.requests(), 1);
    let (_, body) = c.mock.seen.lock().unwrap()[0].clone();
    let plain: Value = serde_json::from_slice(&webpush::decrypt(&body, &c.ua, &c.auth).unwrap()).unwrap();
    assert_eq!(plain["title"], "Asha", "a title supplied in the request body is ignored");
    // the recipient (or anyone else) cannot trigger a notification for a message they did not send
    let out = notifications::serve(req("POST", "/api/notifications/enqueue", bearer(status_tok(2, false)), json!({"event": notify_tok(2, 1, 2, 81)})), &c.cfg, Some(c.db.clone())).await;
    assert_eq!(out.status, 403);
    // read-only session, no token, wrong token type
    assert_eq!(notifications::serve(req("POST", "/api/notifications/enqueue", bearer(status_tok(1, true)), json!({"event": notify_tok(1, 1, 2, 82)})), &c.cfg, Some(c.db.clone())).await.status, 403);
    assert_eq!(notifications::serve(req("POST", "/api/notifications/enqueue", None, json!({})), &c.cfg, Some(c.db.clone())).await.status, 401);
    assert_eq!(notifications::serve(req("POST", "/api/notifications/enqueue", bearer(notify_tok(1, 1, 2, 83)), json!({})), &c.cfg, Some(c.db.clone())).await.status, 401);
    assert_eq!(c.requests(), 1);

    // worker: secret required (constant time), wrong secret refused, right one works
    assert_eq!(notifications::serve_worker(req("GET", "/api/worker", None, json!({})), &c.cfg, Some(c.db.clone())).await.status, 401);
    assert_eq!(notifications::serve_worker(req("GET", "/api/worker", bearer("wrong".into()), json!({})), &c.cfg, Some(c.db.clone())).await.status, 401);
    let out = notifications::serve_worker(req("GET", "/api/worker", bearer(WORKER.into()), json!({})), &c.cfg, Some(c.db.clone())).await;
    assert_eq!((out.status, out.body_json()["data"]["active"].clone()), (200, json!(true)));
    let mut hdr = req("POST", "/api/worker", None, json!({}));
    hdr.worker_secret = Some(WORKER.into());
    assert_eq!(notifications::serve_worker(hdr, &c.cfg, Some(c.db.clone())).await.status, 200);
    c.db.drop().await.ok();
}

#[tokio::test]
async fn delivery_is_off_by_default_and_never_claims_success() {
    let c = need!(&[("CHAT_NOTIFICATION_ENABLED", "false")]);
    c.subscribe(2, "push/x").await; // subscription storage itself is a no-op risk; queue must still not send
    let out = notifications::serve(req("POST", "/api/notifications/enqueue", Some(format!("Bearer {}", status_tok(1, false))), json!({"event": notify_tok(1, 1, 2, 90)})), &c.cfg, Some(c.db.clone())).await;
    assert_eq!((out.status, out.body_json()["error"].clone()), (503, json!("notifications_disabled")));
    let rep = notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    assert_eq!(rep.processed, 0);
    let w = notifications::serve_worker(req("GET", "/api/worker", Some(format!("Bearer {WORKER}")), json!({})), &c.cfg, Some(c.db.clone())).await;
    assert_eq!(w.body_json()["data"]["active"], false);
    assert_eq!(c.requests(), 0);
    c.db.drop().await.ok();
}

/// Phase 2.2: the FIRST attempt of a new message must never wait behind an older overdue (retry) job. Before the fix the
/// "run now" step claimed the oldest due job of the whole queue, found it was not one of the new ones, put it back and
/// stopped - so the new notification waited for the next retry run.
#[tokio::test]
async fn first_attempt_is_not_blocked_by_an_older_overdue_job() {
    let c = need!(&[]);
    c.subscribe(2, "push/dev1").await;
    let old = notifications::enqueue(&c.db, &c.cfg, &c.ev(19)).await.unwrap();
    assert_eq!(old.len(), 1);
    c.make_due(19).await; // an older retry that is already overdue
    let ids = notifications::enqueue(&c.db, &c.cfg, &c.ev(20)).await.unwrap();
    assert_eq!(ids.len(), 1);
    let rep = notifications::run_due(&c.db, &c.cfg, ids.len() as u32, Some(&ids)).await.unwrap();
    assert_eq!((rep.sent, rep.processed), (1, 1), "the new message is pushed on its first attempt");
    assert_eq!(c.requests(), 1, "exactly one push request (for the NEW message only)");
    assert_eq!(c.job(20).await.get_str("status").unwrap(), "sent");
    let older = c.job(19).await;
    assert_eq!((older.get_str("status").unwrap(), older.get_i32("attempts").unwrap()), ("pending", 0), "the older job is untouched, not charged an attempt");
    // the retry run (GitHub Actions / piggy-back) still picks the older job up, once
    notifications::run_due(&c.db, &c.cfg, 10, None).await.unwrap();
    assert_eq!(c.requests(), 2);
    assert_eq!(c.job(19).await.get_str("status").unwrap(), "sent");
    c.db.drop().await.ok();
}

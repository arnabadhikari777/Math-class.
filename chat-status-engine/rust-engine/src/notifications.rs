//! Durable chat-notification queue on MongoDB + the worker that delivers / retries it.
//!
//! Delivery is REAL (see webpush.rs) and OFF by default (CHAT_NOTIFICATION_ENABLED=false): the Math Class Python push
//! system stays the active chat sender until the operator deliberately switches over. A job is marked "sent" only after
//! the push service answered 2xx - push acceptance is NOT "delivered" or "seen" and never touches message_receipts.
use chrono::Utc;
use futures_util::TryStreamExt;
use mongodb::bson::{doc, Bson, DateTime, Document};
use mongodb::options::{FindOneAndUpdateOptions, ReturnDocument};
use mongodb::Database;
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::time::{Duration, Instant};
use subtle::ConstantTimeEq;

use crate::auth::{self, Claims};
use crate::config::Config;
use crate::db;
use crate::http::{self, Incoming, Outgoing};
use crate::receipts::{auth_failure, rate_ok};
use crate::webpush::{self, PushOutcome, Vapid};

const STALE_CLAIM_SECONDS: i64 = 300;
const PIGGYBACK_JOBS: u32 = 5;
const WORKER_BUDGET_SECONDS: u64 = 20;

/// One structured, secret-free line per stage (message id + conversation id + a short correlation id + milliseconds). Never
/// the token, the push endpoint, the keys, the title or the message text. Appears in the Vercel function logs.
fn trace(stage: &str, mid: i64, corr: &str, fields: &str) {
    eprintln!("chat_push_trace stage={stage} mid={mid} corr={corr} {fields}");
}
fn corr_of(jti: &str) -> String {
    jti.chars().filter(|c| c.is_ascii_alphanumeric()).take(8).collect()
}

fn ms(secs: i64) -> DateTime {
    DateTime::from_millis(secs * 1000)
}
fn now_secs() -> i64 {
    Utc::now().timestamp()
}
fn endpoint_hash(endpoint: &str) -> String {
    let mut h = Sha256::new();
    h.update(endpoint.as_bytes());
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

/// Delay before attempt number `attempts + 1`: base * 2^(attempts-1), capped, and never earlier than Retry-After.
pub fn backoff_seconds(cfg: &Config, attempts: u32, retry_after: u64) -> u64 {
    let exp = cfg.base_delay_seconds.saturating_mul(1u64 << attempts.saturating_sub(1).min(20));
    exp.min(cfg.max_delay_seconds).max(retry_after.min(cfg.max_delay_seconds.max(retry_after)))
}

// ---------------------------------------------------------------------------------------------- subscriptions

pub async fn save_subscription(db: &Database, cfg: &Config, student: i64, endpoint: &str, p256dh: &str, auth_key: &str) -> Result<bool, String> {
    if !webpush::endpoint_allowed(endpoint, cfg.push_endpoint_override_allowed) || !webpush::keys_valid(p256dh, auth_key) {
        return Ok(false);
    }
    let now = DateTime::now();
    db.collection::<Document>("device_subscriptions")
        .update_one(
            doc! {"student_id": student, "endpoint_hash": endpoint_hash(endpoint)},
            doc! {"$set": {"endpoint": endpoint, "p256dh": p256dh, "auth": auth_key, "disabled": false, "fail_count": 0, "updated_at": now},
                  "$setOnInsert": {"created_at": now}},
        )
        .upsert(true)
        .await
        .map_err(|e| e.to_string())?;
    Ok(true)
}

// ---------------------------------------------------------------------------------------------- enqueue

pub struct NotifyEvent {
    pub sender: i64,
    pub recipient: i64,
    pub message_id: i64,
    pub conversation_id: i64,
    pub title: String,
    pub jti: String,
}

#[derive(Debug, PartialEq, Eq)]
pub enum NotifyError {
    Invalid,
    Forbidden,
}

/// The "notify" event token is issued by Math Class only to the SENDER of a stored message and carries the recipient and a
/// display name. Nothing about WHO to notify or WHAT to show is taken from the request body.
pub fn notify_from_claims(c: &Claims) -> Result<NotifyEvent, NotifyError> {
    if c.act.as_deref() != Some("notify") {
        return Err(NotifyError::Invalid);
    }
    let (mid, cid, snd, rcp) = (c.mid.ok_or(NotifyError::Invalid)?, c.cid.ok_or(NotifyError::Invalid)?, c.snd.ok_or(NotifyError::Invalid)?, c.rcp.ok_or(NotifyError::Invalid)?);
    if mid <= 0 || cid <= 0 || snd <= 0 || rcp <= 0 || snd == rcp || c.ro {
        return Err(NotifyError::Invalid);
    }
    if c.sid != snd {
        return Err(NotifyError::Forbidden);
    }
    let jti = c.jti.clone().filter(|j| !j.is_empty() && j.len() <= 64).ok_or(NotifyError::Invalid)?;
    let title: String = c.nm.clone().unwrap_or_default().chars().filter(|c| !c.is_control()).take(60).collect();
    Ok(NotifyEvent { sender: snd, recipient: rcp, message_id: mid, conversation_id: cid, title: if title.is_empty() { "New message".into() } else { title }, jti })
}

/// One job per active device of the recipient. A repeated message (same idem_key) adds nothing.
pub async fn enqueue(db: &Database, cfg: &Config, ev: &NotifyEvent) -> Result<Vec<mongodb::bson::oid::ObjectId>, mongodb::error::Error> {
    let now = now_secs();
    let subs: Vec<Document> = db
        .collection::<Document>("device_subscriptions")
        .find(doc! {"student_id": ev.recipient, "disabled": {"$ne": true}})
        .await?
        .try_collect()
        .await?;
    let queue = db.collection::<Document>("notification_queue");
    let mut created = vec![];
    for s in subs {
        let sub_id = s.get_object_id("_id").unwrap();
        let job = doc! {
            "idem_key": format!("chat:{}:{}", ev.message_id, sub_id.to_hex()),
            "student_id": ev.recipient, "subscription_id": sub_id, "message_id": ev.message_id, "conversation_id": ev.conversation_id,
            "kind": "chat", "corr": corr_of(&ev.jti), "title": &ev.title, "body": "You have a new message.", "url": format!("/chat/{}", ev.conversation_id),
            "status": "pending", "attempts": 0, "next_attempt_at": ms(now),
            "created_at": ms(now), "updated_at": ms(now),
            "expires_at": ms(now + cfg.notification_ttl_seconds as i64),
            "purge_at": ms(now + (cfg.notification_ttl_seconds + cfg.retention_seconds) as i64),
        };
        match queue.insert_one(job).await {
            Ok(r) => {
                if let Bson::ObjectId(id) = r.inserted_id {
                    created.push(id);
                }
            }
            Err(e) if db::is_duplicate_key(&e) => {} // already queued: idempotent
            Err(e) => return Err(e),
        }
    }
    Ok(created)
}

// ---------------------------------------------------------------------------------------------- worker

#[derive(Default, Debug, PartialEq, Eq)]
pub struct WorkerReport {
    pub processed: u32,
    pub sent: u32,
    pub retried: u32,
    pub failed: u32,
    pub skipped: u32,
    pub expired: u32,
    pub gone: u32,
}

async fn finish(db: &Database, id: &mongodb::bson::oid::ObjectId, status: &str, extra: Document) -> Result<(), mongodb::error::Error> {
    let mut set = doc! {"status": status, "updated_at": DateTime::now()};
    set.extend(extra);
    db.collection::<Document>("notification_queue").update_one(doc! {"_id": id}, doc! {"$set": set, "$unset": {"claimed_at": ""}}).await?;
    Ok(())
}

async fn attempt_log(db: &Database, job: &Document, attempt: i32, outcome: &str, detail: &str, _purge: DateTime) {
    let _ = db
        .collection::<Document>("notification_attempts")
        .update_one(doc! {"job_id": job.get_object_id("_id").unwrap(), "attempt": attempt},
                    doc! {"$set": {"outcome": outcome, "detail": detail, "at": DateTime::now()}})
        .await;
}

/// Reserve "attempt N of this job" in the unique (job_id, attempt) index BEFORE sending. If another worker already holds
/// that attempt the insert is rejected and this worker must not send: at most one push request per job attempt, even if the
/// database's claim step were ever to hand the same job to two workers.
async fn reserve_attempt(db: &Database, job: &Document, attempt: i32, purge: DateTime) -> Result<bool, mongodb::error::Error> {
    match db
        .collection::<Document>("notification_attempts")
        .insert_one(doc! {"job_id": job.get_object_id("_id").unwrap(), "attempt": attempt, "outcome": "started",
                          "student_id": job.get_i64("student_id").unwrap_or(0), "at": DateTime::now(), "purge_at": purge})
        .await
    {
        Ok(_) => Ok(true),
        Err(e) if db::is_duplicate_key(&e) => Ok(false),
        Err(e) => Err(e),
    }
}

/// Deliver ONE already-claimed job.
async fn deliver(db: &Database, cfg: &Config, job: &Document, rep: &mut WorkerReport) -> Result<(), mongodb::error::Error> {
    let id = job.get_object_id("_id").unwrap();
    let attempts = job.get_i32("attempts").unwrap_or(0) + 1; // this attempt's number: the claim returns the document as it was BEFORE it incremented the counter
    let purge = job.get_datetime("purge_at").copied().unwrap_or_else(|_| DateTime::now());
    let now = now_secs();
    if job.get_datetime("expires_at").map(|d| d.timestamp_millis() / 1000 <= now).unwrap_or(true) {
        rep.processed += 1;
        rep.expired += 1;
        return finish(db, &id, "expired", doc! {}).await;
    }
    // a message that is already seen needs no push
    if let Some(r) = db.collection::<Document>("message_receipts").find_one(doc! {"message_id": job.get_i64("message_id").unwrap_or(0)}).await? {
        if r.get_i32("rank").unwrap_or(0) >= 2 {
            rep.processed += 1;
            rep.skipped += 1;
            return finish(db, &id, "skipped", doc! {"last_error": "already_seen"}).await;
        }
    }
    let sub = db.collection::<Document>("device_subscriptions").find_one(doc! {"_id": job.get_object_id("subscription_id").unwrap(), "disabled": {"$ne": true}}).await?;
    let Some(sub) = sub else {
        rep.processed += 1;
        rep.skipped += 1;
        return finish(db, &id, "skipped", doc! {"last_error": "no_subscription"}).await;
    };
    if !reserve_attempt(db, job, attempts, purge).await? {
        return Ok(()); // another worker owns this attempt
    }
    rep.processed += 1;
    let payload = json!({"title": job.get_str("title").unwrap_or("New message"), "body": job.get_str("body").unwrap_or(""),
                         "url": job.get_str("url").unwrap_or("/"), "tag": format!("chat-{}", job.get_i64("conversation_id").unwrap_or(0))}).to_string();
    let ttl = (job.get_datetime("expires_at").unwrap().timestamp_millis() / 1000 - now).max(1) as u64;
    let push_started = Instant::now();
    let mid_for_trace = job.get_i64("message_id").unwrap_or(0);
    trace("push_start", mid_for_trace, &corr_of(job.get_str("corr").unwrap_or("-")), &format!("attempt={attempts}"));
    let outcome = webpush::send(
        sub.get_str("endpoint").unwrap_or(""), sub.get_str("p256dh").unwrap_or(""), sub.get_str("auth").unwrap_or(""), payload.as_bytes(), ttl,
        &Vapid { private: &cfg.vapid_private, public: &cfg.vapid_public, email: &cfg.vapid_email },
        Duration::from_secs(cfg.send_timeout_seconds), now,
    )
    .await;
    let push_ms = push_started.elapsed().as_millis();
    let outcome_name = match &outcome {
        PushOutcome::Sent => "accepted",
        PushOutcome::Gone => "gone",
        PushOutcome::Transient { .. } => "transient_error",
        PushOutcome::Permanent(_) => "permanent_error",
    };
    trace("push_response", mid_for_trace, &corr_of(job.get_str("corr").unwrap_or("-")), &format!("attempt={attempts} outcome={outcome_name} push_ms={push_ms}"));
    let subs = db.collection::<Document>("device_subscriptions");
    match outcome {
        PushOutcome::Sent => {
            rep.sent += 1;
            attempt_log(db, job, attempts, "sent", "accepted by push service", purge).await;
            subs.update_one(doc! {"_id": sub.get_object_id("_id").unwrap()}, doc! {"$set": {"fail_count": 0, "last_success_at": DateTime::now()}}).await?;
            finish(db, &id, "sent", doc! {"attempts": attempts}).await
        }
        PushOutcome::Gone => {
            rep.gone += 1;
            attempt_log(db, job, attempts, "gone", "subscription expired", purge).await;
            subs.update_one(doc! {"_id": sub.get_object_id("_id").unwrap()}, doc! {"$set": {"disabled": true, "updated_at": DateTime::now()}}).await?;
            finish(db, &id, "gone", doc! {"attempts": attempts}).await
        }
        PushOutcome::Transient { retry_after, detail } => {
            subs.update_one(doc! {"_id": sub.get_object_id("_id").unwrap()}, doc! {"$inc": {"fail_count": 1}}).await?;
            attempt_log(db, job, attempts, "transient_error", &detail, purge).await;
            if attempts as u32 >= cfg.max_attempts {
                rep.failed += 1;
                return finish(db, &id, "failed", doc! {"attempts": attempts, "last_error": detail}).await;
            }
            let delay = backoff_seconds(cfg, attempts as u32, retry_after) as i64;
            if now + delay >= job.get_datetime("expires_at").unwrap().timestamp_millis() / 1000 {
                rep.expired += 1;
                return finish(db, &id, "expired", doc! {"attempts": attempts, "last_error": detail}).await;
            }
            rep.retried += 1;
            finish(db, &id, "pending", doc! {"attempts": attempts, "last_error": detail, "next_attempt_at": ms(now + delay)}).await
        }
        PushOutcome::Permanent(detail) => {
            rep.failed += 1;
            attempt_log(db, job, attempts, "permanent_error", &detail, purge).await;
            finish(db, &id, "failed", doc! {"attempts": attempts, "last_error": detail}).await
        }
    }
}

/// Atomically take ONE due job (or one whose worker died > 5 minutes ago). Two workers can never get the same job.
///
/// `only`: when given, ONLY these jobs can be claimed. The "first attempt right after enqueue" step must never claim (and
/// then hand back) an older overdue job instead of the brand-new one - that used to leave the new notification waiting for
/// the next retry run.
async fn claim(db: &Database, only: Option<&[mongodb::bson::oid::ObjectId]>) -> Result<Option<Document>, mongodb::error::Error> {
    let now = now_secs();
    let mut filter = doc! {"$or": [
        {"status": "pending", "next_attempt_at": {"$lte": ms(now)}},
        {"status": "processing", "claimed_at": {"$lt": ms(now - STALE_CLAIM_SECONDS)}},
    ]};
    if let Some(ids) = only {
        filter.insert("_id", doc! {"$in": ids.iter().map(|i| Bson::ObjectId(*i)).collect::<Vec<Bson>>()});
    }
    db.collection::<Document>("notification_queue")
        .find_one_and_update(
            filter,
            doc! {"$set": {"status": "processing", "claimed_at": ms(now), "updated_at": ms(now)}, "$inc": {"attempts": 1}},
        )
        .sort(doc! {"next_attempt_at": 1})
        .with_options(FindOneAndUpdateOptions::builder().return_document(ReturnDocument::Before).build())
        .await
}

/// Mark overdue jobs expired and delete old finished ones (also done by TTL indexes where available).
pub async fn cleanup(db: &Database, cfg: &Config) -> Result<u64, mongodb::error::Error> {
    let q = db.collection::<Document>("notification_queue");
    let now = DateTime::now();
    q.update_many(doc! {"status": {"$in": ["pending", "processing"]}, "expires_at": {"$lte": now}}, doc! {"$set": {"status": "expired", "updated_at": now}}).await?;
    let del = q.delete_many(doc! {"status": {"$nin": ["pending", "processing"]}, "purge_at": {"$lte": now}}).await?;
    let _ = cfg;
    db.collection::<Document>("notification_attempts").delete_many(doc! {"purge_at": {"$lte": now}}).await?;
    Ok(del.deleted_count)
}

/// Deliver due jobs (at most `limit`, within the time budget). `only` restricts the run to specific job ids (used right after enqueue).
pub async fn run_due(db: &Database, cfg: &Config, limit: u32, only: Option<&[mongodb::bson::oid::ObjectId]>) -> Result<WorkerReport, mongodb::error::Error> {
    let mut rep = WorkerReport::default();
    if !cfg.notification_enabled {
        return Ok(rep);
    }
    let started = Instant::now();
    if only.is_none() {
        cleanup(db, cfg).await?;
    }
    while rep.processed < limit && started.elapsed().as_secs() < WORKER_BUDGET_SECONDS {
        let Some(job) = claim(db, only).await? else { break };
        if let Some(ids) = only {
            // not one of ours: put it straight back, untouched
            if !ids.contains(&job.get_object_id("_id").unwrap()) {
                db.collection::<Document>("notification_queue").update_one(doc! {"_id": job.get_object_id("_id").unwrap()}, doc! {"$set": {"status": "pending"}, "$inc": {"attempts": -1}, "$unset": {"claimed_at": ""}}).await?;
                break;
            }
        }
        deliver(db, cfg, &job, &mut rep).await?;
    }
    Ok(rep)
}

// ---------------------------------------------------------------------------------------------- HTTP

#[derive(Deserialize, Default)]
struct SubBody {
    #[serde(default)]
    endpoint: String,
    #[serde(default)]
    keys: SubKeys,
}
#[derive(Deserialize, Default)]
struct SubKeys {
    #[serde(default)]
    p256dh: String,
    #[serde(default)]
    auth: String,
}
#[derive(Deserialize, Default)]
struct EnqueueBody {
    #[serde(default)]
    event: String,
}

/// /api/notifications/{subscription,unsubscribe,enqueue,status}
pub async fn serve(req: Incoming, cfg: &Config, db_override: Option<Database>) -> Outgoing {
    let extra = match http::cors(&req, cfg) {
        Ok(e) => e,
        Err(done) => return done,
    };
    http::finish(route(req, cfg, db_override).await, extra)
}

async fn open_db(cfg: &Config, db_override: Option<Database>) -> Result<Database, Outgoing> {
    let d = match db_override {
        Some(d) => d,
        None => db::database(cfg).await.map_err(|e| {
            log::error!("notifications: mongo unavailable: {e}");
            Outgoing::error(503, "db_unavailable", "The status database is unavailable.")
        })?,
    };
    db::ensure_indexes(&d).await.map_err(|e| {
        log::error!("notifications: index setup failed: {e}");
        Outgoing::error(503, "db_unavailable", "The status database is unavailable.")
    })?;
    Ok(d)
}

async fn route(req: Incoming, cfg: &Config, db_override: Option<Database>) -> Outgoing {
    let t0 = Instant::now();
    let problems = cfg.validate();
    if !problems.is_empty() {
        log::error!("notifications: invalid configuration: {}", problems.join("; "));
        return Outgoing::error(503, "misconfigured", "The status engine is not configured.");
    }
    if !cfg.enabled {
        return Outgoing::error(503, "disabled", "The status engine is turned off.");
    }
    let path = req.path.split('?').next().unwrap_or("").trim_end_matches('/').to_string();
    let action = ["subscription", "unsubscribe", "enqueue", "status"].into_iter().find(|a| path.ends_with(&format!("/{a}")));
    let Some(action) = action else { return Outgoing::error(404, "not_found", "Unknown endpoint.") };
    let want = if action == "status" { "GET" } else { "POST" };
    if !req.method.eq_ignore_ascii_case(want) {
        return Outgoing::error(405, "method_not_allowed", "Wrong HTTP method.").with_header("allow", want);
    }
    let raw = auth::bearer(req.authorization.as_deref()).unwrap_or_default();
    let claims = match auth::verify(&raw, cfg, "status") {
        Ok(c) => c,
        Err(e) => return auth_failure(e, &req),
    };
    if !rate_ok(cfg, &format!("sid:{}", claims.sid)) {
        return Outgoing::error(429, "rate_limited", "Too many requests.").with_header("retry-after", "10");
    }
    if action == "status" {
        // lets the browser learn (without secrets) whether Vercel is the active chat sender
        return Outgoing::ok(json!({"notifications_enabled": cfg.notification_enabled, "vapid_public_key": if cfg.notification_enabled { cfg.vapid_public.as_str() } else { "" }}));
    }
    if claims.ro {
        return Outgoing::error(403, "readonly", "Read-only session: nothing is changed.");
    }
    if !cfg.notification_enabled {
        return Outgoing::error(503, "notifications_disabled", "Chat notifications are not sent from this engine.");
    }
    let db = match open_db(cfg, db_override).await {
        Ok(d) => d,
        Err(o) => return o,
    };
    match action {
        "subscription" => {
            let b: SubBody = match http::parse_body(&req, cfg) {
                Ok(b) => b,
                Err(o) => return o,
            };
            match save_subscription(&db, cfg, claims.sid, &b.endpoint, &b.keys.p256dh, &b.keys.auth).await {
                Ok(true) => Outgoing::ok(json!({"saved": true})),
                Ok(false) => Outgoing::error(400, "bad_subscription", "The push subscription is not valid."),
                Err(e) => {
                    log::error!("notifications: save failed: {e}");
                    Outgoing::error(503, "db_unavailable", "The status database is unavailable.")
                }
            }
        }
        "unsubscribe" => {
            let b: SubBody = match http::parse_body(&req, cfg) {
                Ok(b) => b,
                Err(o) => return o,
            };
            match db.collection::<Document>("device_subscriptions").update_one(doc! {"student_id": claims.sid, "endpoint_hash": endpoint_hash(&b.endpoint)}, doc! {"$set": {"disabled": true, "updated_at": DateTime::now()}}).await {
                Ok(_) => Outgoing::ok(json!({"removed": true})),
                Err(_) => Outgoing::error(503, "db_unavailable", "The status database is unavailable."),
            }
        }
        _ => {
            let b: EnqueueBody = match http::parse_body(&req, cfg) {
                Ok(b) => b,
                Err(o) => return o,
            };
            let ev_claims = match auth::verify(&b.event, cfg, "event") {
                Ok(c) if c.sid == claims.sid => c,
                Ok(_) => return Outgoing::error(403, "forbidden", "Not allowed."),
                Err(_) => return Outgoing::error(400, "invalid_event", "The event is not valid."),
            };
            let ev = match notify_from_claims(&ev_claims) {
                Ok(e) => e,
                Err(NotifyError::Forbidden) => return Outgoing::error(403, "forbidden", "Not allowed."),
                Err(_) => return Outgoing::error(400, "invalid_event", "The event is not valid."),
            };
            let db_ready_ms = t0.elapsed().as_millis();
            let corr = corr_of(&ev.jti);
            // stage 4: the function received the request. since_issue_ms = time since Math Class signed the event (right after the message was saved)
            trace("received", ev.message_id, &corr, &format!("since_issue_ms={} db_ready_ms={db_ready_ms}", (Utc::now().timestamp() - ev_claims.iat).max(0) * 1000));
            let enq_started = Instant::now();
            let ids = match enqueue(&db, cfg, &ev).await {
                Ok(i) => i,
                Err(e) => {
                    log::error!("notifications: enqueue failed: {e}");
                    return Outgoing::error(503, "db_unavailable", "The status database is unavailable.");
                }
            };
            // first attempt right away for the new jobs; then (piggyback) a few overdue retries, so retries also happen without any scheduler
            let enqueue_ms = enq_started.elapsed().as_millis();
            trace("queued", ev.message_id, &corr, &format!("jobs={} enqueue_ms={enqueue_ms}", ids.len()));
            let first_started = Instant::now();
            let first = run_due(&db, cfg, ids.len() as u32, Some(&ids)).await.unwrap_or_default();
            let first_ms = first_started.elapsed().as_millis();
            let _ = ev.sender;
            let extra = if cfg.retry_enabled { run_due(&db, cfg, PIGGYBACK_JOBS, None).await.unwrap_or_default() } else { WorkerReport::default() };
            trace("done", ev.message_id, &corr, &format!("sent_now={} first_attempt_ms={first_ms} total_ms={}", first.sent, t0.elapsed().as_millis()));
            // timing_ms: numbers only (no secrets), so the browser's trace can show where the time went even without access to the Vercel logs
            Outgoing::ok(json!({"queued": ids.len(), "sent_now": first.sent, "retry_processed": extra.processed,
                                "timing_ms": {"db_ready": db_ready_ms as u64, "enqueue": enqueue_ms as u64, "first_attempt": first_ms as u64, "total": t0.elapsed().as_millis() as u64}}))
        }
    }
}

/// /api/worker (GET or POST) - called by Vercel Cron (daily on Hobby) and/or an external scheduler. Secret required.
pub async fn serve_worker(req: Incoming, cfg: &Config, db_override: Option<Database>) -> Outgoing {
    let problems = cfg.validate();
    if !problems.is_empty() {
        log::error!("worker: invalid configuration: {}", problems.join("; "));
        return Outgoing::error(503, "misconfigured", "The status engine is not configured.");
    }
    if !(req.method.eq_ignore_ascii_case("GET") || req.method.eq_ignore_ascii_case("POST")) {
        return Outgoing::error(405, "method_not_allowed", "Wrong HTTP method.");
    }
    // Vercel Cron sends "Authorization: Bearer $CRON_SECRET"; external schedulers may use X-Worker-Secret. Compared in constant time.
    let given = req.worker_secret.clone().or_else(|| auth::bearer(req.authorization.as_deref())).unwrap_or_default();
    let ok = cfg.worker_secret.len() >= crate::config::MIN_SECRET_LEN && given.as_bytes().ct_eq(cfg.worker_secret.as_bytes()).unwrap_u8() == 1;
    if !ok {
        return auth_failure(auth::AuthError::Invalid, &req);
    }
    if !cfg.enabled || !cfg.notification_enabled || !cfg.retry_enabled {
        return Outgoing::ok(json!({"active": false, "reason": "chat notifications or retry are switched off", "processed": 0}));
    }
    let db = match open_db(cfg, db_override).await {
        Ok(d) => d,
        Err(o) => return o,
    };
    match run_due(&db, cfg, cfg.batch_size, None).await {
        Ok(r) => Outgoing::ok(json!({"active": true, "processed": r.processed, "sent": r.sent, "retried": r.retried, "failed": r.failed,
                                      "skipped": r.skipped, "expired": r.expired, "gone": r.gone})),
        Err(e) => {
            log::error!("worker: failed: {e}");
            Outgoing::error(503, "db_unavailable", "The status database is unavailable.")
        }
    }
}

//! Message receipts: sent -> delivered -> seen, monotonic, idempotent, race-safe.
//!
//! SOURCE OF TRUTH: the Math Class SQLite `chat_messages.status` stays authoritative. The Math Class backend issues a
//! signed event token for (student, message, conversation, sender, recipient, action) ONLY AFTER it has stored that state
//! itself. This service therefore records a mirror that can never get ahead of SQLite, and the browser shows
//! max(sqlite, mongo) - two copies of the same monotonic fact, never two competing truths.
use chrono::{TimeZone, Utc};
use futures_util::TryStreamExt;
use mongodb::bson::{doc, Bson, DateTime, Document};
use mongodb::{Collection, Database};
use serde::Deserialize;
use serde_json::{json, Value};

use crate::auth::{self, AuthError, Claims};
use crate::config::Config;
use crate::db;
use crate::http::{self, Incoming, Limiter, Outgoing};

pub const MAX_EVENTS: usize = 50;
pub const MAX_BATCH_IDS: usize = 100;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Status {
    Sent = 0,
    Delivered = 1,
    Seen = 2,
}

impl Status {
    pub fn as_str(self) -> &'static str {
        match self {
            Status::Sent => "sent",
            Status::Delivered => "delivered",
            Status::Seen => "seen",
        }
    }
    pub fn parse(s: &str) -> Option<Status> {
        match s {
            "sent" => Some(Status::Sent),
            "delivered" => Some(Status::Delivered),
            "seen" => Some(Status::Seen),
            _ => None,
        }
    }
    pub fn rank(self) -> i32 {
        self as i32
    }
    fn field(self) -> &'static str {
        match self {
            Status::Sent => "sent_at",
            Status::Delivered => "delivered_at",
            Status::Seen => "seen_at",
        }
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum ReceiptError {
    Forbidden,
    Invalid,
    Conflict,
    Db(String),
}

impl From<mongodb::error::Error> for ReceiptError {
    fn from(e: mongodb::error::Error) -> Self {
        ReceiptError::Db(e.to_string())
    }
}

/// The signed facts of one event token, validated.
#[derive(Debug, Clone)]
pub struct Event {
    pub status: Status,
    pub actor: i64,
    pub message_id: i64,
    pub conversation_id: i64,
    pub sender_id: i64,
    pub recipient_id: i64,
    pub jti: String,
    pub exp: i64,
}

/// Turn verified event-token claims into an Event, enforcing WHO may perform WHICH action.
pub fn event_from_claims(c: &Claims) -> Result<Event, ReceiptError> {
    let status = c.act.as_deref().and_then(Status::parse).ok_or(ReceiptError::Invalid)?;
    let (mid, cid, snd, rcp) = (
        c.mid.ok_or(ReceiptError::Invalid)?,
        c.cid.ok_or(ReceiptError::Invalid)?,
        c.snd.ok_or(ReceiptError::Invalid)?,
        c.rcp.ok_or(ReceiptError::Invalid)?,
    );
    if mid <= 0 || cid <= 0 || snd <= 0 || rcp <= 0 || snd == rcp || c.ro {
        return Err(ReceiptError::Invalid);
    }
    let allowed = match status {
        Status::Sent => c.sid == snd,                  // only the author reports "sent"
        Status::Delivered | Status::Seen => c.sid == rcp, // only the recipient reports "delivered" / "seen"
    };
    if !allowed {
        return Err(ReceiptError::Forbidden);
    }
    let jti = c.jti.clone().filter(|j| !j.is_empty() && j.len() <= 64).ok_or(ReceiptError::Invalid)?;
    Ok(Event { status, actor: c.sid, message_id: mid, conversation_id: cid, sender_id: snd, recipient_id: rcp, jti, exp: c.exp })
}

fn coll(db: &Database) -> Collection<Document> {
    db.collection("message_receipts")
}

/// Apply one event. Never moves a receipt backwards (Seen stays Seen even if a late "delivered" arrives), never creates a
/// duplicate record (unique index + duplicate-key == "already at least this far"), safe under concurrent calls.
/// Returns (receipt, applied).
pub async fn apply(db: &Database, ev: &Event) -> Result<(Document, bool), ReceiptError> {
    let receipts = coll(db);
    let now = DateTime::now();

    // 1. replay of the very same signed event: answer from the stored receipt
    let dedup = db.collection::<Document>("event_deduplication");
    let dkey = format!("evt:{}", ev.jti);
    if dedup.find_one(doc! {"key": &dkey}).await?.is_some() {
        if let Some(r) = receipts.find_one(doc! {"message_id": ev.message_id}).await? {
            return Ok((r, false));
        }
    }

    // 2. the stored record must describe the same message / conversation / people
    if let Some(existing) = receipts.find_one(doc! {"message_id": ev.message_id}).await? {
        let same = existing.get_i64("conversation_id").ok() == Some(ev.conversation_id)
            && existing.get_i64("sender_id").ok() == Some(ev.sender_id)
            && existing.get_i64("recipient_id").ok() == Some(ev.recipient_id);
        if !same {
            return Err(ReceiptError::Conflict);
        }
    }

    // 3. monotonic, atomic advance: matches only while the stored rank is LOWER. If a record already exists with a rank
    //    >= the new one the filter does not match, the upsert tries to insert, and the unique index rejects it - which
    //    means "nothing to do". That also resolves the insert-vs-insert race between two devices.
    let mut set = doc! {"status": ev.status.as_str(), "rank": ev.status.rank(), "updated_at": now};
    set.insert(ev.status.field(), now);
    let res = receipts
        .update_one(
            doc! {"message_id": ev.message_id, "rank": {"$lt": ev.status.rank()}},
            doc! {"$set": set, "$setOnInsert": {
                "conversation_id": ev.conversation_id, "sender_id": ev.sender_id, "recipient_id": ev.recipient_id, "created_at": now}},
        )
        .upsert(true)
        .await;
    let applied = match res {
        Ok(r) => {
            r.modified_count > 0 || r.upserted_id.is_some()
        }
        Err(e) if db::is_duplicate_key(&e) => false,
        Err(e) => return Err(e.into()),
    };

    // 4. fill earlier timestamps that are missing (e.g. Seen arrived before Delivered/Sent) - never overwrites
    for (st, field) in [(Status::Sent, "sent_at"), (Status::Delivered, "delivered_at")] {
        if ev.status > st || (ev.status == st && !applied) {
            receipts
                .update_one(
                    doc! {"message_id": ev.message_id, field: {"$exists": false}, "rank": {"$gte": st.rank()}},
                    doc! {"$set": {field: now}},
                )
                .await?;
        }
    }

    // 5. remember the event id (ignore a concurrent duplicate)
    let expires = DateTime::from_millis((ev.exp.max(Utc::now().timestamp()) + 3600) * 1000);
    if let Err(e) = dedup.insert_one(doc! {"key": &dkey, "created_at": now, "expires_at": expires}).await {
        if !db::is_duplicate_key(&e) {
            return Err(e.into());
        }
    }
    let r = receipts.find_one(doc! {"message_id": ev.message_id}).await?.ok_or_else(|| ReceiptError::Db("receipt vanished".into()))?;
    Ok((r, applied))
}

fn iso(d: &Document, k: &str) -> Value {
    match d.get(k) {
        Some(Bson::DateTime(t)) => Utc.timestamp_millis_opt(t.timestamp_millis()).single().map(|x| json!(x.to_rfc3339())).unwrap_or(Value::Null),
        _ => Value::Null,
    }
}

pub fn receipt_json(d: &Document) -> Value {
    json!({
        "message_id": d.get_i64("message_id").unwrap_or(0),
        "conversation_id": d.get_i64("conversation_id").unwrap_or(0),
        "status": d.get_str("status").unwrap_or("sent"),
        "sent_at": iso(d, "sent_at"),
        "delivered_at": iso(d, "delivered_at"),
        "seen_at": iso(d, "seen_at"),
    })
}

/// Receipts of the given messages, but ONLY those the caller sent or received.
pub async fn batch_for(db: &Database, student: i64, ids: &[i64]) -> Result<Vec<Document>, ReceiptError> {
    let ids: Vec<i64> = ids.iter().copied().filter(|i| *i > 0).take(MAX_BATCH_IDS).collect();
    if ids.is_empty() {
        return Ok(vec![]);
    }
    let cur = coll(db)
        .find(doc! {"message_id": {"$in": ids}, "$or": [{"sender_id": student}, {"recipient_id": student}]})
        .await?;
    Ok(cur.try_collect().await?)
}

// ------------------------------------------------------------------------------------------------- HTTP

static LIMITER: std::sync::OnceLock<Limiter> = std::sync::OnceLock::new();
static AUTH_LIMITER: std::sync::OnceLock<Limiter> = std::sync::OnceLock::new();

pub(crate) fn auth_failure(e: AuthError, req: &Incoming) -> Outgoing {
    let l = AUTH_LIMITER.get_or_init(|| Limiter::new(30));
    if !l.allow(&req.client_ip) {
        return Outgoing::error(429, "rate_limited", "Too many requests.");
    }
    match e {
        AuthError::Expired => Outgoing::error(401, "token_expired", "The token expired. Request a new one."),
        AuthError::Misconfigured => Outgoing::error(503, "misconfigured", "The status engine is not configured."),
        _ => Outgoing::error(401, "unauthorized", "Authentication failed."),
    }
}

pub(crate) fn rate_ok(cfg: &Config, key: &str) -> bool {
    LIMITER.get_or_init(|| Limiter::new(cfg.rate_limit_per_minute)).allow(key)
}

#[derive(Deserialize, Default)]
struct EventsBody {
    #[serde(default)]
    events: Vec<String>,
}
#[derive(Deserialize, Default)]
struct BatchBody {
    #[serde(default)]
    message_ids: Vec<i64>,
}

/// /api/receipts/events (POST) and /api/receipts/batch (POST). `db_override` is for tests.
pub async fn serve(req: Incoming, cfg: &Config, db_override: Option<Database>) -> Outgoing {
    let extra = match http::cors(&req, cfg) {
        Ok(e) => e,
        Err(done) => return done,
    };
    http::finish(route(req, cfg, db_override).await, extra)
}

async fn route(req: Incoming, cfg: &Config, db_override: Option<Database>) -> Outgoing {
    let problems = cfg.validate();
    if !problems.is_empty() {
        log::error!("receipts: invalid configuration: {}", problems.join("; "));
        return Outgoing::error(503, "misconfigured", "The status engine is not configured.");
    }
    if !cfg.enabled || !cfg.receipts_enabled {
        return Outgoing::error(503, "disabled", "Receipts are turned off.");
    }
    let path_only = req.path.split('?').next().unwrap_or("").trim_end_matches('/');
    let action = if path_only.ends_with("/events") {
        "events"
    } else if path_only.ends_with("/batch") {
        "batch"
    } else {
        return Outgoing::error(404, "not_found", "Unknown endpoint.");
    };
    if !req.method.eq_ignore_ascii_case("POST") {
        return Outgoing::error(405, "method_not_allowed", "Wrong HTTP method.").with_header("allow", "POST");
    }
    let raw = auth::bearer(req.authorization.as_deref()).unwrap_or_default();
    let status_claims = match auth::verify(&raw, cfg, "status") {
        Ok(c) => c,
        Err(e) => return auth_failure(e, &req),
    };
    if !rate_ok(cfg, &format!("sid:{}", status_claims.sid)) {
        return Outgoing::error(429, "rate_limited", "Too many requests.").with_header("retry-after", "10");
    }
    let db = match db_override {
        Some(d) => d,
        None => match db::database(cfg).await {
            Ok(d) => d,
            Err(e) => {
                log::error!("receipts: mongo unavailable: {e}");
                return Outgoing::error(503, "db_unavailable", "The status database is unavailable.");
            }
        },
    };
    if let Err(e) = db::ensure_indexes(&db).await {
        log::error!("receipts: index setup failed: {e}");
        return Outgoing::error(503, "db_unavailable", "The status database is unavailable.");
    }
    if action == "batch" {
        let body: BatchBody = match http::parse_body(&req, cfg) {
            Ok(b) => b,
            Err(o) => return o,
        };
        return match batch_for(&db, status_claims.sid, &body.message_ids).await {
            Ok(rows) => Outgoing::ok(json!({"receipts": rows.iter().map(receipt_json).collect::<Vec<_>>()})),
            Err(_) => Outgoing::error(503, "db_unavailable", "The status database is unavailable."),
        };
    }
    // events: the status token proves WHO is calling (and that the session is not read-only); every event token proves WHAT
    if status_claims.ro {
        return Outgoing::error(403, "readonly", "Read-only session: receipts are not updated.");
    }
    let body: EventsBody = match http::parse_body(&req, cfg) {
        Ok(b) => b,
        Err(o) => return o,
    };
    if body.events.is_empty() || body.events.len() > MAX_EVENTS {
        return Outgoing::error(400, "bad_request", "Send between 1 and 50 events.");
    }
    let mut results = Vec::new();
    for tok in &body.events {
        let item = match auth::verify(tok, cfg, "event") {
            Err(AuthError::Expired) => json!({"ok": false, "error": "token_expired"}),
            Err(_) => json!({"ok": false, "error": "invalid_event"}),
            Ok(c) if c.sid != status_claims.sid => json!({"ok": false, "error": "forbidden"}),
            Ok(c) => match event_from_claims(&c) {
                Err(ReceiptError::Forbidden) => json!({"ok": false, "error": "forbidden"}),
                Err(_) => json!({"ok": false, "error": "invalid_event"}),
                Ok(ev) => match apply(&db, &ev).await {
                    Ok((r, applied)) => json!({"ok": true, "applied": applied, "receipt": receipt_json(&r)}),
                    Err(ReceiptError::Conflict) => json!({"ok": false, "error": "conflict", "message_id": ev.message_id}),
                    Err(e) => {
                        log::error!("receipts: apply failed: {e:?}");
                        return Outgoing::error(503, "db_unavailable", "The status database is unavailable.");
                    }
                },
            },
        };
        results.push(item);
    }
    Outgoing::ok(json!({"results": results}))
}

//! MongoDB client (cached, a failed connect is not cached) and the Rust-owned indexes.
use mongodb::bson::doc;
use mongodb::options::{ClientOptions, IndexOptions};
use mongodb::{Client, Database, IndexModel};
use std::collections::HashSet;
use std::sync::Mutex as StdMutex;
use std::time::Duration;
use tokio::sync::Mutex;

use crate::config::Config;

static CLIENT: Mutex<Option<Client>> = Mutex::const_new(None);
// databases whose indexes were already created by THIS instance (keyed by name: tests use several databases)
static INDEXED: StdMutex<Option<HashSet<String>>> = StdMutex::new(None);

pub async fn database(cfg: &Config) -> Result<Database, mongodb::error::Error> {
    let mut guard = CLIENT.lock().await;
    if let Some(c) = guard.as_ref() {
        return Ok(c.database(&cfg.database_name));
    }
    let mut opts = ClientOptions::parse(&cfg.mongo_uri).await?;
    let t = Duration::from_millis(cfg.mongo_timeout_ms);
    opts.server_selection_timeout = Some(t);
    opts.connect_timeout = Some(t);
    opts.max_pool_size = Some(5);
    let client = Client::with_options(opts)?;
    // fail fast (and do not cache) when the database cannot be reached
    client.database(&cfg.database_name).run_command(doc! {"ping": 1}).await?;
    *guard = Some(client.clone());
    Ok(client.database(&cfg.database_name))
}

fn idx(keys: mongodb::bson::Document, name: &str, unique: bool) -> IndexModel {
    IndexModel::builder()
        .keys(keys)
        .options(IndexOptions::builder().name(name.to_string()).unique(unique).build())
        .build()
}

fn ttl(field: &str, name: &str, after_secs: u64) -> IndexModel {
    IndexModel::builder()
        .keys(doc! {field: 1})
        .options(IndexOptions::builder().name(name.to_string()).expire_after(Duration::from_secs(after_secs)).build())
        .build()
}

/// Idempotent; runs once per instance. TTL indexes exist ONLY on temporary records
/// (dedup keys, notification jobs/attempts). message_receipts and user_presence are permanent: no TTL.
pub async fn ensure_indexes(db: &Database) -> Result<(), mongodb::error::Error> {
    let key = db.name().to_string();
    if INDEXED.lock().unwrap().get_or_insert_with(HashSet::new).contains(&key) {
        return Ok(());
    }
    db.collection::<mongodb::bson::Document>("message_receipts")
        .create_indexes([
            idx(doc! {"message_id": 1}, "uq_message", true),
            idx(doc! {"sender_id": 1, "conversation_id": 1, "message_id": -1}, "ix_sender_conv", false),
            idx(doc! {"recipient_id": 1, "conversation_id": 1, "message_id": -1}, "ix_recipient_conv", false),
        ])
        .await?;
    db.collection::<mongodb::bson::Document>("notification_queue")
        .create_indexes([
            idx(doc! {"idem_key": 1}, "uq_idem", true),
            idx(doc! {"status": 1, "next_attempt_at": 1}, "ix_due", false),
            idx(doc! {"student_id": 1, "message_id": 1}, "ix_student_message", false),
        ])
        .await?;
    db.collection::<mongodb::bson::Document>("notification_attempts")
        .create_indexes([idx(doc! {"job_id": 1, "attempt": 1}, "uq_job_attempt", true)])
        .await?;
    db.collection::<mongodb::bson::Document>("device_subscriptions")
        .create_indexes([
            idx(doc! {"student_id": 1, "endpoint_hash": 1}, "uq_student_endpoint", true),
            idx(doc! {"student_id": 1, "disabled": 1}, "ix_student_active", false),
        ])
        .await?;
    db.collection::<mongodb::bson::Document>("event_deduplication")
        .create_indexes([idx(doc! {"key": 1}, "uq_key", true)])
        .await?;
    db.collection::<mongodb::bson::Document>("engine_metadata")
        .update_one(doc! {"_id": "rust_schema"}, doc! {"$set": {"version": 2, "updated_at": mongodb::bson::DateTime::now()}})
        .upsert(true)
        .await?;
    // cleanup-only TTL indexes: never required for correctness, so a server without TTL support is tolerated
    for (coll, field, name) in [
        ("event_deduplication", "expires_at", "ttl_dedup"),
        ("notification_queue", "purge_at", "ttl_queue"),
        ("notification_attempts", "purge_at", "ttl_attempts"),
    ] {
        if let Err(e) = db.collection::<mongodb::bson::Document>(coll).create_indexes([ttl(field, name, 0)]).await {
            log::warn!("TTL index {name} not created (cleanup only): {e}");
        }
    }
    INDEXED.lock().unwrap().get_or_insert_with(HashSet::new).insert(key);
    Ok(())
}

pub fn is_duplicate_key(e: &mongodb::error::Error) -> bool {
    use mongodb::error::{ErrorKind, WriteFailure};
    match e.kind.as_ref() {
        ErrorKind::Write(WriteFailure::WriteError(we)) => we.code == 11000,
        ErrorKind::InsertMany(im) => im.write_errors.as_ref().map_or(false, |v| v.iter().any(|w| w.code == 11000)),
        ErrorKind::Command(c) => c.code == 11000,
        _ => false,
    }
}

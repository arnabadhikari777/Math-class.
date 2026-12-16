//! Chat Status Engine (Rust half): receipts + durable notification queue + web push.
pub mod auth;
pub mod config;
pub mod db;
pub mod glue;
pub mod health;
pub mod http;
pub mod notifications;
pub mod receipts;
pub mod webpush;

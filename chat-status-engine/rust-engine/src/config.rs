//! Environment configuration with validation. Secrets only ever come from environment variables.
use std::collections::HashMap;

pub const MIN_SECRET_LEN: usize = 32;

#[derive(Clone, Debug)]
pub struct Config {
    pub enabled: bool,
    pub receipts_enabled: bool,
    pub notification_enabled: bool,
    pub retry_enabled: bool,
    pub mongo_uri: String,
    pub database_name: String,
    pub mongo_timeout_ms: u64,
    pub jwt_secret: String,
    pub token_ttl_seconds: u64,
    pub issuer: String,
    pub audience: String,
    pub cors_origins: Vec<String>,
    pub rate_limit_per_minute: u32,
    pub max_body_bytes: usize,
    pub notification_ttl_seconds: u64,
    pub max_attempts: u32,
    pub base_delay_seconds: u64,
    pub max_delay_seconds: u64,
    pub batch_size: u32,
    pub retention_seconds: u64,
    pub worker_secret: String,
    pub vapid_public: String,
    pub vapid_private: String,
    pub vapid_email: String,
    pub send_timeout_seconds: u64,
    pub push_endpoint_override_allowed: bool,
    errors: Vec<String>,
}

impl Config {
    pub fn from_env() -> Self {
        let vars: HashMap<String, String> = std::env::vars().collect();
        Self::from_map(&vars)
    }

    pub fn from_map(vars: &HashMap<String, String>) -> Self {
        let mut errors = Vec::new();
        let get = |k: &str| vars.get(k).map(|s| s.trim().to_string()).unwrap_or_default();
        let s = |k: &str, d: &str| {
            let v = get(k);
            if v.is_empty() { d.to_string() } else { v }
        };
        let b = |k: &str, d: bool, errors: &mut Vec<String>| match get(k).to_lowercase().as_str() {
            "" => d,
            "1" | "true" | "yes" | "on" => true,
            "0" | "false" | "no" | "off" => false,
            _ => {
                errors.push(format!("{k} must be true or false"));
                d
            }
        };
        let n = |k: &str, d: u64, lo: u64, hi: u64, errors: &mut Vec<String>| {
            let raw = get(k);
            if raw.is_empty() {
                return d;
            }
            match raw.parse::<u64>() {
                Ok(v) if v >= lo && v <= hi => v,
                _ => {
                    errors.push(format!("{k} must be a whole number from {lo} to {hi}"));
                    d
                }
            }
        };
        let enabled = b("CHAT_STATUS_ENABLED", false, &mut errors);
        let receipts_enabled = b("CHAT_STATUS_RECEIPTS_ENABLED", true, &mut errors);
        // Delivery of chat notifications from Vercel is OFF unless explicitly switched on (the Python sender is the default).
        let notification_enabled = b("CHAT_NOTIFICATION_ENABLED", false, &mut errors);
        let retry_enabled = b("CHAT_NOTIFICATION_RETRY_ENABLED", true, &mut errors);
        let cfg = Config {
            enabled,
            receipts_enabled,
            notification_enabled,
            retry_enabled,
            mongo_uri: s("CHAT_STATUS_MONGODB_URI", ""),
            database_name: s("CHAT_STATUS_DATABASE_NAME", "chat_status_engine"),
            mongo_timeout_ms: n("CHAT_STATUS_MONGODB_TIMEOUT_MS", 5000, 500, 20000, &mut errors),
            jwt_secret: s("CHAT_STATUS_JWT_SECRET", ""),
            token_ttl_seconds: n("CHAT_STATUS_TOKEN_TTL_SECONDS", 300, 60, 3600, &mut errors),
            issuer: s("CHAT_STATUS_ISSUER", "arnab-math-class"),
            audience: s("CHAT_STATUS_AUDIENCE", "chat-status-engine"),
            cors_origins: get("CHAT_STATUS_CORS_ORIGINS")
                .split(',')
                .map(|o| o.trim().trim_end_matches('/').to_string())
                .filter(|o| !o.is_empty())
                .collect(),
            rate_limit_per_minute: n("CHAT_STATUS_RATE_LIMIT", 120, 10, 6000, &mut errors) as u32,
            max_body_bytes: n("CHAT_STATUS_MAX_BODY_BYTES", 65536, 512, 262144, &mut errors) as usize,
            notification_ttl_seconds: n("CHAT_NOTIFICATION_TTL_SECONDS", 259_200, 60, 28 * 86_400, &mut errors),
            max_attempts: n("CHAT_NOTIFICATION_MAX_ATTEMPTS", 8, 1, 50, &mut errors) as u32,
            base_delay_seconds: n("CHAT_NOTIFICATION_RETRY_BASE_DELAY_SECONDS", 60, 1, 86_400, &mut errors),
            max_delay_seconds: n("CHAT_NOTIFICATION_RETRY_MAX_DELAY_SECONDS", 3600, 1, 86_400, &mut errors),
            batch_size: n("CHAT_NOTIFICATION_BATCH_SIZE", 25, 1, 200, &mut errors) as u32,
            retention_seconds: n("CHAT_NOTIFICATION_RETENTION_SECONDS", 604_800, 3600, 90 * 86_400, &mut errors),
            worker_secret: s("CHAT_NOTIFICATION_WORKER_SECRET", ""),
            vapid_public: s("CHAT_VAPID_PUBLIC_KEY", ""),
            vapid_private: s("CHAT_VAPID_PRIVATE_KEY", ""),
            vapid_email: s("CHAT_VAPID_CLAIMS_EMAIL", "").replace("mailto:", ""),
            send_timeout_seconds: n("CHAT_NOTIFICATION_SEND_TIMEOUT_SECONDS", 8, 1, 25, &mut errors),
            // test-only escape hatch: lets integration tests push to a local mock server. Never set in production.
            push_endpoint_override_allowed: b("CHAT_NOTIFICATION_ALLOW_TEST_ENDPOINTS", false, &mut errors),
            errors,
        };
        cfg
    }

    /// Every configuration problem (variable names only, never values).
    pub fn validate(&self) -> Vec<String> {
        let mut p = self.errors.clone();
        if self.base_delay_seconds > self.max_delay_seconds {
            p.push("CHAT_NOTIFICATION_RETRY_BASE_DELAY_SECONDS must not exceed CHAT_NOTIFICATION_RETRY_MAX_DELAY_SECONDS".into());
        }
        for o in &self.cors_origins {
            if o == "*" {
                p.push("CHAT_STATUS_CORS_ORIGINS must list exact origins; '*' is not allowed".into());
            } else if !(o.starts_with("https://") || o.starts_with("http://localhost") || o.starts_with("http://127.0.0.1")) {
                p.push("CHAT_STATUS_CORS_ORIGINS has an invalid origin (use https://host)".into());
            }
        }
        if !self.enabled {
            return p;
        }
        if self.jwt_secret.len() < MIN_SECRET_LEN {
            p.push(format!("CHAT_STATUS_JWT_SECRET must be at least {MIN_SECRET_LEN} characters"));
        }
        if !(self.mongo_uri.starts_with("mongodb://") || self.mongo_uri.starts_with("mongodb+srv://")) {
            p.push("CHAT_STATUS_MONGODB_URI must start with mongodb:// or mongodb+srv://".into());
        }
        if self.cors_origins.is_empty() {
            p.push("CHAT_STATUS_CORS_ORIGINS is required (the Math Class site origin)".into());
        }
        if self.notification_enabled {
            if self.vapid_public.is_empty() || self.vapid_private.is_empty() || self.vapid_email.is_empty() {
                p.push("CHAT_VAPID_PUBLIC_KEY, CHAT_VAPID_PRIVATE_KEY and CHAT_VAPID_CLAIMS_EMAIL are required when CHAT_NOTIFICATION_ENABLED=true".into());
            }
            if self.worker_secret.len() < MIN_SECRET_LEN {
                p.push(format!("CHAT_NOTIFICATION_WORKER_SECRET must be at least {MIN_SECRET_LEN} characters"));
            }
        }
        p
    }

    pub fn origin_allowed(&self, origin: &str) -> bool {
        !origin.is_empty() && self.cors_origins.iter().any(|o| o.eq_ignore_ascii_case(origin.trim_end_matches('/')))
    }
}

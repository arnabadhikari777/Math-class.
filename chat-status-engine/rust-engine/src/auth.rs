//! HS256 token verification. Bearer header only, strict iss/aud/exp, strict token type.
use jsonwebtoken::{decode, Algorithm, DecodingKey, Validation};
use serde::Deserialize;
use thiserror::Error;

use crate::config::{Config, MIN_SECRET_LEN};

#[derive(Debug, Error, PartialEq, Eq)]
pub enum AuthError {
    #[error("missing token")]
    Missing,
    #[error("invalid token")]
    Invalid,
    #[error("token expired")]
    Expired,
    #[error("wrong token type")]
    WrongType,
    #[error("forbidden")]
    Forbidden,
    #[error("misconfigured")]
    Misconfigured,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Claims {
    pub sid: i64,
    #[serde(default)]
    pub ro: bool,
    pub typ: String,
    #[serde(default)]
    pub act: Option<String>,
    #[serde(default)]
    pub mid: Option<i64>,
    #[serde(default)]
    pub cid: Option<i64>,
    #[serde(default)]
    pub snd: Option<i64>,
    #[serde(default)]
    pub rcp: Option<i64>,
    #[serde(default)]
    pub jti: Option<String>,
    /// display text for a "notify" event: SIGNED by the Math Class backend, never taken from the request body
    #[serde(default)]
    pub nm: Option<String>,
    #[serde(default)]
    pub exp: i64,
    #[serde(default)]
    pub iat: i64,
}

/// "Authorization: Bearer x" -> x. Query strings are never consulted.
pub fn bearer(header: Option<&str>) -> Option<String> {
    let h = header?.trim();
    if h.len() > 7 && h[..7].eq_ignore_ascii_case("bearer ") {
        Some(h[7..].trim().to_string())
    } else {
        None
    }
}

pub fn verify(raw: &str, cfg: &Config, want_type: &str) -> Result<Claims, AuthError> {
    if raw.is_empty() {
        return Err(AuthError::Missing);
    }
    if cfg.jwt_secret.len() < MIN_SECRET_LEN {
        return Err(AuthError::Misconfigured);
    }
    let mut v = Validation::new(Algorithm::HS256);
    v.set_issuer(&[cfg.issuer.as_str()]);
    v.set_audience(&[cfg.audience.as_str()]);
    v.set_required_spec_claims(&["exp", "iss", "aud"]);
    v.validate_exp = true;
    v.leeway = 5;
    let data = decode::<Claims>(raw, &DecodingKey::from_secret(cfg.jwt_secret.as_bytes()), &v).map_err(|e| {
        use jsonwebtoken::errors::ErrorKind::*;
        match e.kind() {
            ExpiredSignature => AuthError::Expired,
            _ => AuthError::Invalid,
        }
    })?;
    let c = data.claims;
    if c.sid <= 0 {
        return Err(AuthError::Invalid);
    }
    if c.typ != want_type {
        return Err(AuthError::WrongType);
    }
    Ok(c)
}

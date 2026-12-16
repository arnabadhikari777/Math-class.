//! Web Push for real: RFC 8291 (aes128gcm payload encryption) + RFC 8292 (VAPID, ES256) + an HTTPS POST.
//! Verified in tests against the RFC 8291 appendix test vector, a decrypt round trip and a local mock push server.
use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes128Gcm, Nonce};
use base64::engine::general_purpose::URL_SAFE_NO_PAD as B64;
use base64::Engine;
use hkdf::Hkdf;
use p256::ecdh::diffie_hellman;
use p256::ecdsa::{signature::Signer, Signature, SigningKey};
use p256::elliptic_curve::sec1::ToEncodedPoint;
use p256::{PublicKey, SecretKey};
use sha2::Sha256;
use std::time::Duration;

const RECORD_SIZE: u32 = 4096;
pub const MAX_PAYLOAD: usize = 3800;

#[derive(Debug, PartialEq, Eq)]
pub enum PushOutcome {
    Sent,
    /// 404 / 410: the subscription is gone - remove it, do not retry.
    Gone,
    /// network error, 408, 429, 5xx: retry later (optionally not before `retry_after` seconds).
    Transient { retry_after: u64, detail: String },
    /// 400/401/403/413 and the like: retrying will not help.
    Permanent(String),
}

pub fn b64d(s: &str) -> Option<Vec<u8>> {
    B64.decode(s.trim_end_matches('=')).ok()
}

pub fn b64e(b: &[u8]) -> String {
    B64.encode(b)
}

/// RFC 8291 section 3.4 + RFC 8188. `as_secret`/`salt` are injectable only for the test vector.
pub fn encrypt(plaintext: &[u8], ua_public: &[u8], auth_secret: &[u8], as_secret: Option<SecretKey>, salt: Option<[u8; 16]>) -> Result<Vec<u8>, String> {
    if plaintext.len() > MAX_PAYLOAD {
        return Err("payload too large".into());
    }
    if auth_secret.len() != 16 {
        return Err("auth secret must be 16 bytes".into());
    }
    let ua_pub = PublicKey::from_sec1_bytes(ua_public).map_err(|_| "bad p256dh key".to_string())?;
    let as_secret = as_secret.unwrap_or_else(|| SecretKey::random(&mut rand::thread_rng()));
    let as_pub = as_secret.public_key().to_encoded_point(false);
    let salt = salt.unwrap_or_else(|| {
        let mut s = [0u8; 16];
        rand::RngCore::fill_bytes(&mut rand::thread_rng(), &mut s);
        s
    });
    let shared = diffie_hellman(as_secret.to_nonzero_scalar(), ua_pub.as_affine());
    let mut key_info = b"WebPush: info\0".to_vec();
    key_info.extend_from_slice(ua_public);
    key_info.extend_from_slice(as_pub.as_bytes());
    let mut ikm = [0u8; 32];
    Hkdf::<Sha256>::new(Some(auth_secret), shared.raw_secret_bytes()).expand(&key_info, &mut ikm).map_err(|_| "hkdf")?;
    let prk = Hkdf::<Sha256>::new(Some(&salt), &ikm);
    let mut cek = [0u8; 16];
    let mut nonce = [0u8; 12];
    prk.expand(b"Content-Encoding: aes128gcm\0", &mut cek).map_err(|_| "hkdf")?;
    prk.expand(b"Content-Encoding: nonce\0", &mut nonce).map_err(|_| "hkdf")?;
    let mut data = plaintext.to_vec();
    data.push(0x02); // last-record delimiter, no extra padding
    let ct = Aes128Gcm::new_from_slice(&cek)
        .map_err(|_| "key")?
        .encrypt(Nonce::from_slice(&nonce), Payload { msg: &data, aad: b"" })
        .map_err(|_| "encrypt")?;
    let mut out = Vec::with_capacity(21 + as_pub.len() + ct.len());
    out.extend_from_slice(&salt);
    out.extend_from_slice(&RECORD_SIZE.to_be_bytes());
    out.push(as_pub.len() as u8);
    out.extend_from_slice(as_pub.as_bytes());
    out.extend_from_slice(&ct);
    Ok(out)
}

/// Inverse of `encrypt`, used by tests (the "browser" side).
pub fn decrypt(body: &[u8], ua_secret: &SecretKey, auth_secret: &[u8]) -> Result<Vec<u8>, String> {
    if body.len() < 21 + 65 + 17 {
        return Err("too short".into());
    }
    let salt = &body[..16];
    let idlen = body[20] as usize;
    let as_pub_bytes = &body[21..21 + idlen];
    let ct = &body[21 + idlen..];
    let as_pub = PublicKey::from_sec1_bytes(as_pub_bytes).map_err(|_| "bad key")?;
    let ua_pub_bytes = ua_secret.public_key().to_encoded_point(false);
    let shared = diffie_hellman(ua_secret.to_nonzero_scalar(), as_pub.as_affine());
    let mut key_info = b"WebPush: info\0".to_vec();
    key_info.extend_from_slice(ua_pub_bytes.as_bytes());
    key_info.extend_from_slice(as_pub_bytes);
    let mut ikm = [0u8; 32];
    Hkdf::<Sha256>::new(Some(auth_secret), shared.raw_secret_bytes()).expand(&key_info, &mut ikm).map_err(|_| "hkdf")?;
    let prk = Hkdf::<Sha256>::new(Some(salt), &ikm);
    let (mut cek, mut nonce) = ([0u8; 16], [0u8; 12]);
    prk.expand(b"Content-Encoding: aes128gcm\0", &mut cek).map_err(|_| "hkdf")?;
    prk.expand(b"Content-Encoding: nonce\0", &mut nonce).map_err(|_| "hkdf")?;
    let mut pt = Aes128Gcm::new_from_slice(&cek).unwrap().decrypt(Nonce::from_slice(&nonce), Payload { msg: ct, aad: b"" }).map_err(|_| "decrypt")?;
    while pt.last() == Some(&0) {
        pt.pop();
    }
    if pt.pop() != Some(0x02) {
        return Err("bad padding".into());
    }
    Ok(pt)
}

/// RFC 8292: `vapid t=<jwt>,k=<public key>`; the JWT is ES256 signed with the VAPID private key.
pub fn vapid_header(endpoint: &str, private_b64: &str, public_b64: &str, subject_email: &str, now: i64) -> Result<String, String> {
    let u = url::Url::parse(endpoint).map_err(|_| "bad endpoint")?;
    let aud = format!("{}://{}", u.scheme(), u.host_str().ok_or("bad endpoint")?).to_string();
    let aud = match u.port() {
        Some(p) => format!("{aud}:{p}"),
        None => aud,
    };
    let key = SigningKey::from_slice(&b64d(private_b64).ok_or("bad VAPID private key")?).map_err(|_| "bad VAPID private key")?;
    let header = b64e(br#"{"typ":"JWT","alg":"ES256"}"#);
    let claims = b64e(serde_json::json!({"aud": aud, "exp": now + 12 * 3600, "sub": format!("mailto:{subject_email}")}).to_string().as_bytes());
    let signing_input = format!("{header}.{claims}");
    let sig: Signature = key.sign(signing_input.as_bytes());
    Ok(format!("vapid t={signing_input}.{}, k={public_b64}", b64e(&sig.to_bytes())))
}

pub fn classify(status: u16, retry_after: Option<&str>) -> PushOutcome {
    match status {
        200..=299 => PushOutcome::Sent,
        404 | 410 => PushOutcome::Gone,
        408 | 429 | 500..=599 => PushOutcome::Transient { retry_after: retry_after.and_then(|v| v.trim().parse().ok()).unwrap_or(0), detail: format!("HTTP {status}") },
        s => PushOutcome::Permanent(format!("HTTP {s}")),
    }
}

pub struct Vapid<'a> {
    pub private: &'a str,
    pub public: &'a str,
    pub email: &'a str,
}

/// Encrypt and POST one notification. Returns what the push service said; NEVER reports Sent unless it answered 2xx.
pub async fn send(endpoint: &str, p256dh: &str, auth: &str, payload: &[u8], ttl: u64, vapid: &Vapid<'_>, timeout: Duration, now: i64) -> PushOutcome {
    let (Some(ua), Some(auth)) = (b64d(p256dh), b64d(auth)) else { return PushOutcome::Permanent("bad subscription keys".into()) };
    let body = match encrypt(payload, &ua, &auth, None, None) {
        Ok(b) => b,
        Err(e) => return PushOutcome::Permanent(e),
    };
    let header = match vapid_header(endpoint, vapid.private, vapid.public, vapid.email, now) {
        Ok(h) => h,
        Err(e) => return PushOutcome::Permanent(e),
    };
    let client = match reqwest::Client::builder().timeout(timeout).redirect(reqwest::redirect::Policy::none()).build() {
        Ok(c) => c,
        Err(_) => return PushOutcome::Transient { retry_after: 0, detail: "client".into() },
    };
    match client
        .post(endpoint)
        .header("Authorization", header)
        .header("Content-Encoding", "aes128gcm")
        .header("Content-Type", "application/octet-stream")
        .header("TTL", ttl.to_string())
        .header("Urgency", "normal")
        .body(body)
        .send()
        .await
    {
        Ok(r) => {
            let ra = r.headers().get("retry-after").and_then(|v| v.to_str().ok()).map(|s| s.to_string());
            classify(r.status().as_u16(), ra.as_deref())
        }
        Err(e) => PushOutcome::Transient { retry_after: 0, detail: if e.is_timeout() { "timeout".into() } else { "network".into() } },
    }
}

const ALLOWED_HOSTS: [&str; 5] = ["fcm.googleapis.com", "android.googleapis.com", "push.services.mozilla.com", "push.apple.com", "notify.windows.com"];

/// SSRF guard, same rules as backend/services/push_validation.py: https, port 443, real push-service hosts only.
pub fn endpoint_allowed(endpoint: &str, allow_test_endpoints: bool) -> bool {
    if endpoint.is_empty() || endpoint.len() > 700 || endpoint.bytes().any(|b| b < 33 || b > 126) {
        return false;
    }
    let Ok(u) = url::Url::parse(endpoint) else { return false };
    if allow_test_endpoints && u.scheme() == "http" && u.host_str() == Some("127.0.0.1") {
        return true;
    }
    if u.scheme() != "https" || !u.username().is_empty() || u.password().is_some() || u.fragment().is_some() || !matches!(u.port(), None | Some(443)) {
        return false;
    }
    let host = u.host_str().unwrap_or("").to_lowercase();
    if host.is_empty() || host.parse::<std::net::IpAddr>().is_ok() {
        return false;
    }
    ALLOWED_HOSTS.iter().any(|s| host == *s || host.ends_with(&format!(".{s}")))
}

pub fn keys_valid(p256dh: &str, auth: &str) -> bool {
    matches!(b64d(p256dh), Some(k) if k.len() == 65 && PublicKey::from_sec1_bytes(&k).is_ok()) && matches!(b64d(auth), Some(a) if a.len() == 16)
}

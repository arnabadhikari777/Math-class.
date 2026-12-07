# -*- coding: utf-8 -*-
"""Zero-Proxy Hosted Verify integration for Email Sender OTP Studio.

Works on PythonAnywhere Free (and any host that blocks outbound HTTP calls)
because the Flask server makes ZERO outbound network requests:
  1. Start: server signs a short-lived HMAC URL and redirects the browser to
     Email Sender's hosted verify.html page (Vercel).
  2. Verify: Email Sender sends & verifies the OTP on its own page, then
     redirects the browser back to /auth/otp-callback with a signed proof.
  3. Callback: server verifies the HMAC signature locally in constant time and
     records the one-time token hash in SQLite so it can never be replayed.
"""

import hashlib
import hmac
import secrets
import time
from urllib.parse import urlencode, urlparse

from backend.config import (
    EMAIL_SENDER_OTP_BASE,
    EMAIL_SENDER_OTP_DOMAIN,
    EMAIL_SENDER_OTP_KEY,
    local_otp_console_enabled,
)

# Max lifetime for the signed /session/start redirect link (seconds)
START_LINK_TTL_SECONDS = 300


def is_hosted_otp_enabled(api_key=None):
    """True when Email Sender OTP Studio Hosted Verify is configured and active."""
    if local_otp_console_enabled():
        return False
    key = EMAIL_SENDER_OTP_KEY if api_key is None else api_key
    return bool(str(key or "").strip())


def get_otp_origin(base_url=None):
    """Return scheme://host origin of EMAIL_SENDER_OTP_BASE (for CSP form-action)."""
    raw = (EMAIL_SENDER_OTP_BASE if base_url is None else base_url) or ""
    try:
        u = urlparse(raw.strip())
        if u.scheme in ("http", "https") and u.netloc:
            return f"{u.scheme}://{u.netloc}"
    except Exception:
        pass
    return "https://email-sender-vercel-otp.vercel.app"


def _normalize_purpose(purpose):
    p = (purpose or "register").strip().lower()
    if p in ("registration", "signup"):
        return "register"
    if p in ("password_reset", "reset", "reset_password"):
        return "forgot_password"
    return p or "register"


def sign_start_payload(api_key, email, purpose, redirect_url, exp):
    """Exact HMAC-SHA256 contract matching vercel-otp/api/v1/otp/session/start.js."""
    msg = f"start:{email}:{purpose}:{redirect_url}:{int(exp)}"
    return hmac.new(
        str(api_key).encode("utf-8"),
        msg.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def sign_verified_payload(api_key, token, email, purpose, exp):
    """Exact HMAC-SHA256 contract matching vercel-otp/api/v1/otp/session/action.js."""
    msg = f"verified:{token}:{email}:{purpose}:{int(exp)}"
    return hmac.new(
        str(api_key).encode("utf-8"),
        msg.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def build_hosted_start_url(
    email,
    purpose,
    redirect_url,
    *,
    api_key=None,
    base_url=None,
    domain=None,
    ttl_seconds=START_LINK_TTL_SECONDS,
    now_ts=None,
):
    """Build the signed Zero-Proxy /session/start redirect URL."""
    key = (EMAIL_SENDER_OTP_KEY if api_key is None else api_key).strip()
    if not key:
        raise ValueError("EMAIL_SENDER_OTP_KEY is not configured")

    base = (EMAIL_SENDER_OTP_BASE if base_url is None else base_url).strip().rstrip("/")
    dom = (EMAIL_SENDER_OTP_DOMAIN if domain is None else domain).strip().lower()
    if dom.startswith("https://"):
        dom = dom[8:]
    elif dom.startswith("http://"):
        dom = dom[7:]
    dom = dom.split("/")[0]
    if dom.startswith("www."):
        dom = dom[4:]

    clean_email = (email or "").strip().lower()
    clean_purpose = _normalize_purpose(purpose)
    clean_redirect = (redirect_url or "").strip()
    exp = int(time.time() if now_ts is None else now_ts) + int(ttl_seconds)
    sig = sign_start_payload(key, clean_email, clean_purpose, clean_redirect, exp)

    params = {
        "email": clean_email,
        "purpose": clean_purpose,
        "redirectUrl": clean_redirect,
        "exp": str(exp),
        "sig": sig,
    }
    if dom:
        params["domain"] = dom
    return f"{base}/session/start?{urlencode(params)}"


def verify_hosted_callback(
    *,
    token,
    email,
    purpose,
    exp,
    sig,
    expected_purpose=None,
    api_key=None,
    now_ts=None,
):
    """Verify the signed callback proof from Email Sender locally (zero HTTP).

    Returns (ok: bool, message: str, normalized_data: dict | None).
    """
    key = (EMAIL_SENDER_OTP_KEY if api_key is None else api_key).strip()
    if not key:
        return False, "OTP verification is not configured on the server.", None

    tok = (token or "").strip()
    clean_email = (email or "").strip().lower()
    clean_purpose = _normalize_purpose(purpose)
    clean_sig = (sig or "").strip().lower()

    if not tok or not clean_email or not clean_sig:
        return False, "Incomplete verification callback. Please try again.", None

    try:
        exp_int = int(exp)
    except (TypeError, ValueError):
        return False, "Invalid verification link. Please try again.", None

    now_int = int(time.time() if now_ts is None else now_ts)
    if exp_int < now_int:
        return False, "Verification link expired. Please request a new OTP.", None

    if expected_purpose is not None:
        if clean_purpose != _normalize_purpose(expected_purpose):
            return False, "Verification purpose mismatch. Please try again.", None

    expected_sig = sign_verified_payload(key, tok, clean_email, clean_purpose, exp_int)
    if not hmac.compare_digest(expected_sig, clean_sig):
        return False, "Invalid verification signature. Please try again.", None

    return True, "Verification successful.", {
        "token": tok,
        "email": clean_email,
        "purpose": clean_purpose,
        "exp": exp_int,
    }


def consume_hosted_token(conn, token, email, purpose):
    """Mark a verified callback token as consumed in otp_codes so it is single-use.

    Returns True if this is the first time seeing the token, False if replayed.
    """
    tok_hash = "es_tok_" + hashlib.sha256(str(token).encode("utf-8")).hexdigest()[:48]
    existing = conn.execute(
        "SELECT id FROM otp_codes WHERE otp_code=? AND purpose=? LIMIT 1",
        (tok_hash, "hosted_token"),
    ).fetchone()
    if existing is not None:
        return False
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S")
    conn.execute(
        """INSERT INTO otp_codes (email, otp_code, purpose, created_at, expires_at, is_used, attempts)
           VALUES (?,?,?,?,?,1,0)""",
        ((email or "").strip().lower(), tok_hash, "hosted_token", now_iso, now_iso),
    )
    conn.commit()
    return True


def create_hosted_reset_ticket(conn, email, ttl_seconds=600):
    """Create a DB-backed single-use password-reset ticket (survives PWA <-> Custom Tab)."""
    clean_email = (email or "").strip().lower()
    raw_ticket = secrets.token_urlsafe(32)
    ticket_hash = "es_rt_" + hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()[:48]
    now_ts = int(time.time())
    exp_ts = now_ts + int(ttl_seconds)
    # Invalidate older unused hosted reset tickets for this email
    conn.execute(
        "UPDATE otp_codes SET is_used=1 WHERE email=? AND purpose='hosted_reset_ticket' AND is_used=0",
        (clean_email,),
    )
    conn.execute(
        """INSERT INTO otp_codes (email, otp_code, purpose, created_at, expires_at, is_used, attempts)
           VALUES (?,?,?,?,?,0,0)""",
        (clean_email, ticket_hash, "hosted_reset_ticket", str(now_ts), str(exp_ts)),
    )
    conn.commit()
    return raw_ticket


def peek_hosted_reset_ticket(conn, raw_ticket):
    """Return verified email for a valid, unused, unexpired reset ticket (or None)."""
    tok = (raw_ticket or "").strip()
    if not tok:
        return None
    ticket_hash = "es_rt_" + hashlib.sha256(tok.encode("utf-8")).hexdigest()[:48]
    row = conn.execute(
        """SELECT email, expires_at FROM otp_codes
           WHERE otp_code=? AND purpose='hosted_reset_ticket' AND is_used=0
           ORDER BY id DESC LIMIT 1""",
        (ticket_hash,),
    ).fetchone()
    if row is None:
        return None
    try:
        if int(row["expires_at"]) < int(time.time()):
            return None
    except (TypeError, ValueError):
        return None
    return (row["email"] or "").strip().lower() or None


def consume_hosted_reset_ticket(conn, raw_ticket, expected_email):
    """Atomically consume a valid reset ticket for expected_email. Returns bool."""
    tok = (raw_ticket or "").strip()
    clean_email = (expected_email or "").strip().lower()
    if not tok or not clean_email:
        return False
    ticket_hash = "es_rt_" + hashlib.sha256(tok.encode("utf-8")).hexdigest()[:48]
    row = conn.execute(
        """SELECT id, email, expires_at FROM otp_codes
           WHERE otp_code=? AND purpose='hosted_reset_ticket' AND is_used=0
           ORDER BY id DESC LIMIT 1""",
        (ticket_hash,),
    ).fetchone()
    if row is None:
        return False
    if (row["email"] or "").strip().lower() != clean_email:
        return False
    try:
        if int(row["expires_at"]) < int(time.time()):
            return False
    except (TypeError, ValueError):
        return False
    cur = conn.execute(
        "UPDATE otp_codes SET is_used=1 WHERE id=? AND is_used=0",
        (row["id"],),
    )
    conn.commit()
    return cur.rowcount == 1

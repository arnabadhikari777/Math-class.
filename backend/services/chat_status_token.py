# -*- coding: utf-8 -*-
"""Short-lived HS256 tokens for the separate Chat Status Engine (Vercel: Go presence + Rust receipts).

Three kinds, all signed with CHAT_STATUS_JWT_SECRET (which never reaches the browser):
  * status  - "this is student N" (+ read-only flag, the student's own "show last seen" setting, and the ids of the
              students they have a chat with, i.e. the only people whose presence they may look up)
  * event   - one receipt action (sent / delivered / seen) for ONE message, bound to the acting student, the message,
              the conversation, the sender and the recipient. Issued only AFTER this backend stored the state in SQLite.
  * event with act="notify" - "the sender of this stored message wants the recipient's phone notified" (Rust sender only).

Nothing here talks to the network, so a Vercel outage can never block a chat request.
"""
import base64
import hashlib
import hmac
import json
import logging
import time
import uuid

from backend import config
from backend.db.connection import get_db

log = logging.getLogger(__name__)
MAX_PEERS = 300
EVENT_TTL_SECONDS = 600


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign(payload):
    secret = (config.CHAT_STATUS_JWT_SECRET or "").encode("utf-8")
    if len(secret) < 32:
        raise RuntimeError("CHAT_STATUS_JWT_SECRET is not configured")
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret, ("%s.%s" % (head, body)).encode("ascii"), hashlib.sha256).digest()
    return "%s.%s.%s" % (head, body, _b64(sig))


def enabled():
    return bool(config.CHAT_STATUS_ENABLED)


def rust_sender_active():
    """True only when the operator deliberately handed CHAT notifications to the Vercel/Rust sender."""
    return bool(config.CHAT_STATUS_ENABLED and config.CHAT_PUSH_SENDER == "rust")


def _base(typ, student_id, ttl):
    now = int(time.time())
    return {"sid": int(student_id), "typ": typ, "iss": config.CHAT_STATUS_ISSUER, "aud": config.CHAT_STATUS_AUDIENCE,
            "iat": now, "exp": now + int(ttl), "sub": str(int(student_id)), "jti": uuid.uuid4().hex}


def peer_ids(conn, me):
    rows = conn.execute("SELECT user_low, user_high FROM chat_conversations WHERE user_low=? OR user_high=? "
                        "ORDER BY last_message_at DESC LIMIT ?", (me, me, MAX_PEERS)).fetchall()
    return [r["user_high"] if r["user_low"] == me else r["user_low"] for r in rows]


def status_token(student_id, readonly=False):
    """Returns (token, ttl) or (None, 0) when the engine is off. Privacy comes from the SAME setting the chat already uses."""
    if not enabled():
        return None, 0
    from backend.services import settings_service
    with get_db() as conn:
        show = bool(settings_service.get(conn, student_id).get("chat_show_last_seen", True))
        peers = peer_ids(conn, student_id)
    ttl = config.CHAT_STATUS_TOKEN_TTL_SECONDS
    payload = _base("status", student_id, ttl)
    payload.update({"ro": bool(readonly), "pls": show, "peers": peers})
    return _sign(payload), ttl


def event_token(actor_id, action, message_id, conversation_id, sender_id, recipient_id, title=None):
    if not enabled() or action not in ("sent", "delivered", "seen", "notify"):
        return None
    payload = _base("event", actor_id, EVENT_TTL_SECONDS)
    payload.update({"ro": False, "act": action, "mid": int(message_id), "cid": int(conversation_id),
                    "snd": int(sender_id), "rcp": int(recipient_id)})
    if action == "notify" and title:
        payload["nm"] = str(title)[:60]      # the text the recipient's phone shows is SIGNED here, not taken from the browser
    return _sign(payload)


def public_config():
    """Everything the browser may know about the engine. No secrets."""
    if not enabled():
        return {"enabled": False}
    return {"enabled": True, "api_url": config.CHAT_STATUS_API_URL,
            "heartbeat_seconds": config.CHAT_STATUS_HEARTBEAT_SECONDS,
            "online_window_seconds": config.CHAT_STATUS_ONLINE_WINDOW_SECONDS,
            "receipt_poll_seconds": config.CHAT_STATUS_RECEIPT_POLL_SECONDS,
            "request_timeout_seconds": config.CHAT_STATUS_REQUEST_TIMEOUT_SECONDS,
            "rust_push": rust_sender_active()}

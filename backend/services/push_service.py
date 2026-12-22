# -*- coding: utf-8 -*-
"""Web Push (VAPID): a durable database queue (push_outbox) and the code that delivers it.

A job is one notification for one device. "sent" means the push service ACCEPTED it, not that the
phone showed it, so accepted pushes are never resent. Only failures to hand it over are retried.
"""

import json
import logging
import time
from datetime import datetime
from email.utils import parsedate_to_datetime

from flask import g, has_request_context, request

from backend import config
from backend.config import PUSH_ENABLED, VAPID_CLAIMS_EMAIL, VAPID_PRIVATE_KEY, VAPID_PUBLIC_KEY
from backend.db.connection import get_db
from backend.services import push_validation
from backend.utils.timeutil import now_ist_iso

log = logging.getLogger(__name__)
STALE_CLAIM_SECONDS = 300      # a worker that died mid-send releases its job after this

try:
    from pywebpush import webpush, WebPushException
    WEBPUSH_OK = True
except ImportError:
    WEBPUSH_OK = False

    class WebPushException(Exception):
        response = None

_last_run = 0.0


def vapid_problems():
    """Human-readable configuration problems (an empty list = the key pair is usable). Never returns secrets."""
    problems = []
    if not config._bool_env("PUSH_ENABLED", True):
        return problems                                   # switched off on purpose
    if not VAPID_PUBLIC_KEY:
        problems.append("VAPID_PUBLIC_KEY is empty")
    if not VAPID_PRIVATE_KEY:
        problems.append("VAPID_PRIVATE_KEY is empty")
    if not VAPID_CLAIMS_EMAIL:
        problems.append("VAPID_CLAIMS_EMAIL (or EMAIL_ADDRESS) is empty")
    if VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY and WEBPUSH_OK:
        try:
            import base64
            from cryptography.hazmat.primitives import serialization
            from py_vapid import Vapid
            pub = Vapid.from_string(VAPID_PRIVATE_KEY).public_key.public_bytes(
                serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            configured = base64.urlsafe_b64decode(VAPID_PUBLIC_KEY + "=" * (-len(VAPID_PUBLIC_KEY) % 4))
            if pub != configured:
                problems.append("VAPID_PUBLIC_KEY does not belong to VAPID_PRIVATE_KEY (browsers will subscribe "
                                "with one key and the server will sign with the other, so every push is rejected)")
        except Exception as e:
            problems.append("VAPID key pair could not be read (%s)" % type(e).__name__)
    return problems


def ttl_for(kind):
    return {"chat": config.CHAT_PUSH_TTL_SECONDS,
            "announcement": config.ANNOUNCEMENT_PUSH_TTL_SECONDS}.get(kind, config.PUSH_DEFAULT_TTL_SECONDS)


def _wants_push(conn, student_id):
    from backend.services import settings_service
    return bool(settings_service.get(conn, student_id).get("notif_push", True))


def enqueue(conn, title, message, link="", class_name="", student_id=None, kind="other",
            event_key=None, message_id=None):
    """Add one job per eligible device. The caller commits. A repeated event_key adds nothing."""
    if not PUSH_ENABLED:
        return 0
    sql = ("SELECT p.id, p.student_id, p.endpoint, p.expires_at FROM push_subscriptions p "
           "JOIN students s ON s.id=p.student_id WHERE s.is_blocked=0 AND COALESCE(s.is_archived,0)=0")
    args = []
    if student_id:
        sql += " AND s.id=?"
        args.append(int(student_id))
    elif class_name:
        sql += " AND s.class_name=?"
        args.append(class_name)
    now, now_iso, added = time.time(), now_ist_iso(), 0
    event_key = event_key or "adhoc:%r" % now
    wants = {}
    for row in conn.execute(sql, args).fetchall():
        ok, _err = push_validation.validate_endpoint(row["endpoint"])
        if not ok or (row["expires_at"] and row["expires_at"] < now_iso):
            conn.execute("DELETE FROM push_subscriptions WHERE id=?", (row["id"],))
            continue
        sid = row["student_id"]
        if sid not in wants:
            wants[sid] = _wants_push(conn, sid)
        if not wants[sid]:
            continue
        added += conn.execute(
            "INSERT OR IGNORE INTO push_outbox (idem_key, student_id, subscription_id, kind, title, body, url, "
            "tag, message_id, next_attempt_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            ("%s:%d" % (event_key, row["id"]), sid, row["id"], kind, title[:120], message[:240], link or "/",
             event_key[:60], message_id, now, now, now)).rowcount
    return added


def send_push_to_class(title, message, link="", class_name="", student_id=None, conn=None, **meta):
    """Queue a push. With ``conn`` the caller commits and then calls kick(). Never raises."""
    if not PUSH_ENABLED:
        return
    try:
        if conn is not None:
            conn.execute("SAVEPOINT push_q")
            try:
                enqueue(conn, title, message, link, class_name, student_id, **meta)
            except Exception:
                conn.execute("ROLLBACK TO push_q")
                raise
            finally:
                conn.execute("RELEASE push_q")
            return
        with get_db() as own:
            enqueue(own, title, message, link, class_name, student_id, **meta)
            own.commit()
        kick()
    except Exception as e:
        log.error("push: could not queue (%s)", type(e).__name__)


def kick():
    """Deliver soon: after the current response has been sent, or right now outside a request."""
    if not PUSH_ENABLED or config.PUSH_WORKER_MODE != "inline":
        return
    if has_request_context():
        g.push_kick = True
    else:
        process_due()


def _after_request(response):
    """Also retries due jobs on later visits (at most once per poll interval). No threads are created."""
    if PUSH_ENABLED and config.PUSH_WORKER_MODE == "inline" and request.endpoint != "static":
        if g.pop("push_kick", False) or time.time() - _last_run >= config.PUSH_RETRY_POLL_INTERVAL_SECONDS:
            response.call_on_close(process_due)
    return response


def init_app(app):
    app.after_request(_after_request)
    if not WEBPUSH_OK and config._bool_env("PUSH_ENABLED", True):
        log.warning("push: pywebpush is not installed, so phone notifications cannot be delivered (pip install -r requirements.txt)")
    for problem in vapid_problems():
        log.warning("push: NOT ACTIVE - %s. Phone notifications stay off until this is fixed.", problem)


def _claim():
    """Atomically take ONE due job, so two workers can never send the same one."""
    now = time.time()
    with get_db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM push_outbox WHERE (status='pending' AND next_attempt_at<=?) "
            "OR (status='processing' AND claimed_at<?) ORDER BY next_attempt_at, id LIMIT 1",
            (now, now - STALE_CLAIM_SECONDS)).fetchone()
        if row:
            conn.execute("UPDATE push_outbox SET status='processing', claimed_at=?, updated_at=? WHERE id=?",
                         (now, now, row["id"]))
        conn.commit()
    return row


def _finish(job_id, status, attempts=None, next_at=None, error=None):
    with get_db() as conn:
        conn.execute("UPDATE push_outbox SET status=?, attempts=COALESCE(?,attempts), "
                     "next_attempt_at=COALESCE(?,next_attempt_at), last_error=?, updated_at=? WHERE id=?",
                     (status, attempts, next_at, error, time.time(), job_id))
        conn.commit()


def _retry_after(response):
    value = (getattr(response, "headers", None) or {}).get("Retry-After")
    if not value:
        return 0
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return 0


def _deliver(job):
    with get_db() as conn:
        sub = conn.execute(
            "SELECT p.* FROM push_subscriptions p JOIN students s ON s.id=p.student_id "
            "WHERE p.id=? AND p.student_id=? AND s.is_blocked=0 AND COALESCE(s.is_archived,0)=0",
            (job["subscription_id"], job["student_id"])).fetchone()
        wanted = sub is not None and _wants_push(conn, job["student_id"])
        msg = None
        if job["message_id"]:
            msg = conn.execute("SELECT body, kind, status, deleted_for_all FROM chat_messages WHERE id=?",
                               (job["message_id"],)).fetchone()
    if msg is not None:
        with get_db() as conn:          # the recipient already cleared this chat: nothing to announce
            if conn.execute("SELECT 1 FROM chat_clears c JOIN chat_messages m ON m.conversation_id=c.conversation_id "
                            "WHERE m.id=? AND c.student_id=? AND c.upto_id>=m.id",
                            (job["message_id"], job["student_id"])).fetchone():
                wanted = False
    ttl = ttl_for(job["kind"])
    if not wanted or (job["message_id"] and (msg is None or msg["deleted_for_all"] or msg["status"] == "seen")):
        return _finish(job["id"], "skipped")
    if time.time() - job["created_at"] > ttl:
        return _finish(job["id"], "expired")
    body = job["body"]
    if job["kind"] == "chat" and job["message_id"]:
        body = "You have a new message."
        if config.CHAT_PUSH_INCLUDE_MESSAGE_PREVIEW and msg["kind"] == "text":
            clean = " ".join("".join(c for c in msg["body"] if c.isprintable() or c.isspace()).split())
            body = clean[:100] + ("\u2026" if len(clean) > 100 else "")
    data = {"title": job["title"], "body": body, "url": job["url"], "tag": job["tag"],
            "icon": config.PUSH_NOTIFICATION_ICON}
    if job["kind"] == "chat" and job["message_id"]:
        from backend.services import chat_push_ack
        data["ack"] = chat_push_ack.make(job["student_id"], job["message_id"], ttl)
    payload = json.dumps(data)
    attempts = job["attempts"] + 1
    try:
        webpush(subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                data=payload, vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": "mailto:%s" % VAPID_CLAIMS_EMAIL}, ttl=ttl,
                timeout=config.PUSH_SEND_TIMEOUT_SECONDS)
    except Exception as e:
        response = getattr(e, "response", None)
        status = getattr(response, "status_code", None)
        error = "HTTP %s" % status if status else type(e).__name__
        with get_db() as conn:
            if status in (404, 410):     # this device unsubscribed: remove only this subscription
                conn.execute("DELETE FROM push_subscriptions WHERE id=?", (sub["id"],))
            else:
                conn.execute("UPDATE push_subscriptions SET fail_count=fail_count+1, last_failure_at=? WHERE id=?",
                             (now_ist_iso(), sub["id"]))
            conn.commit()
        if status in (404, 410):
            return _finish(job["id"], "gone", attempts, error=error)
        network = isinstance(e, (OSError, TimeoutError))      # requests' errors are OSError subclasses
        transient = status in (408, 429) or (status or 0) >= 500 or (status is None and network)
        if transient and config.PUSH_RETRY_ENABLED and attempts < config.PUSH_RETRY_MAX_ATTEMPTS:
            delay = min(config.PUSH_RETRY_BASE_DELAY_SECONDS * 2 ** (attempts - 1), config.PUSH_RETRY_MAX_DELAY_SECONDS)
            delay = max(delay, _retry_after(response))        # never earlier than the service asked
            return _finish(job["id"], "pending", attempts, time.time() + delay, error)
        hint = (" - the push service rejected our VAPID signature; check that VAPID_PUBLIC_KEY/VAPID_PRIVATE_KEY are one pair "
                "and that this device subscribed with the current public key") if status in (401, 403) else ""
        log.warning("push: job %s failed for good after %d attempt(s): %s%s", job["id"], attempts, error, hint)
        return _finish(job["id"], "failed", attempts, error=error)
    with get_db() as conn:
        conn.execute("UPDATE push_subscriptions SET fail_count=0, last_success_at=? WHERE id=?",
                     (now_ist_iso(), sub["id"]))
        conn.commit()
    _finish(job["id"], "sent", attempts)


def process_due(limit=None, budget=None):
    """Send up to one batch of due jobs. Returns how many were handled. Never raises."""
    global _last_run
    if not PUSH_ENABLED:
        return 0
    if not WEBPUSH_OK:
        log.warning("push: pywebpush is not installed; jobs stay queued (pip install -r requirements.txt)")
        return 0
    _last_run = started = time.time()
    budget = config.PUSH_INLINE_BUDGET_SECONDS if budget is None else budget
    done = 0
    try:
        with get_db() as conn:
            conn.execute("DELETE FROM push_outbox WHERE status NOT IN ('pending','processing') AND updated_at<?",
                         (started - config.PUSH_JOB_RETENTION_SECONDS,))
            conn.commit()
        while done < (limit or config.PUSH_RETRY_BATCH_SIZE) and time.time() - started < budget:
            job = _claim()
            if job is None:
                break
            _deliver(job)
            done += 1
    except Exception as e:
        log.error("push: queue processing error (%s)", type(e).__name__)
    return done

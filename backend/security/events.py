# -*- coding: utf-8 -*-
"""Security event log: a rotating file (``logs/security.log``) plus the ``security_events`` table.

* Every field is redacted and cut to one short line, so a password, token, API key or private message can never be
  written, and a hostile value cannot forge extra log lines.
* Retention: the file rotates (1 MB x 5 by default); table rows older than SECURITY_EVENT_RETENTION_DAYS (90) are removed.
* Critical events (severity ``critical``) also send ONE e-mail per kind per hour to SECURITY_ALERT_EMAIL (or EMAIL_ADDRESS)
  when mail is configured. Nothing here needs Redis or a permanently running worker.
"""
import logging
import logging.handlers
import os
import time

from flask import has_request_context, request, session

from backend.config import BASE_DIR
from backend.db.connection import get_db
from backend.security.redaction import RedactingFilter, clean_value
from backend.utils.timeutil import now_ist_iso

SEVERITIES = ("info", "notice", "warning", "critical")
_logger = logging.getLogger("security")
_file_ready = False
_last_purge = 0.0
_alert_sent = {}


def log_dir():
    return os.environ.get("SECURITY_LOG_DIR", "").strip() or os.path.join(BASE_DIR, "logs")


def _setup_file_logger():
    global _file_ready
    if _file_ready:
        return
    _file_ready = True
    _logger.setLevel(logging.INFO)
    _logger.propagate = True            # also reaches the normal server log (already redacted)
    try:
        folder = log_dir()
        os.makedirs(folder, exist_ok=True)
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
        path = os.path.join(folder, "security.log")
        keep = max(1, min(50, int(os.environ.get("SECURITY_LOG_BACKUPS", "5") or 5)))
        size = max(100_000, min(50_000_000, int(os.environ.get("SECURITY_LOG_MAX_BYTES", "1000000") or 1000000)))
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=size, backupCount=keep, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        handler.addFilter(RedactingFilter())
        _logger.addHandler(handler)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception as exc:            # a read-only disk must never break the site
        logging.getLogger(__name__).warning("security log file unavailable (%s)", type(exc).__name__)


def client_ip():
    """The caller's IP as seen after ProxyFix. Never trusts a raw X-Forwarded-For header by itself."""
    if not has_request_context():
        return ""
    return (request.remote_addr or "unknown")[:64]


def actor():
    if not has_request_context():
        return "system"
    if session.get("impersonating"):
        return "teacher-as-student:%s" % session.get("student_id")
    if session.get("is_teacher"):
        return "teacher"
    if session.get("student_id"):
        return "student:%s" % session.get("student_id")
    return "anonymous"


def _ensure_table(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS security_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, kind TEXT NOT NULL,
        severity TEXT NOT NULL DEFAULT 'info', actor TEXT NOT NULL DEFAULT '', ip TEXT NOT NULL DEFAULT '',
        path TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '')""")


def log_event(kind, severity="info", detail="", actor_name=None, ip=None, path=None):
    """Record one security event. Never raises."""
    try:
        sev = severity if severity in SEVERITIES else "info"
        who = clean_value(actor_name if actor_name is not None else actor(), 60)
        addr = clean_value(ip if ip is not None else client_ip(), 64)
        where = clean_value(path if path is not None else (request.path if has_request_context() else ""), 160)
        text = clean_value(detail, 300)
        _setup_file_logger()
        level = {"info": logging.INFO, "notice": logging.INFO, "warning": logging.WARNING, "critical": logging.ERROR}[sev]
        _logger.log(level, "%s sev=%s actor=%s ip=%s path=%s %s", clean_value(kind, 60), sev, who, addr, where, text)
        try:
            with get_db() as conn:
                try:
                    conn.execute("INSERT INTO security_events (created_at, kind, severity, actor, ip, path, detail) "
                                 "VALUES (?,?,?,?,?,?,?)", (now_ist_iso(), clean_value(kind, 60), sev, who, addr, where, text))
                except Exception:
                    _ensure_table(conn)
                    conn.execute("INSERT INTO security_events (created_at, kind, severity, actor, ip, path, detail) "
                                 "VALUES (?,?,?,?,?,?,?)", (now_ist_iso(), clean_value(kind, 60), sev, who, addr, where, text))
                conn.commit()
        except Exception as exc:
            logging.getLogger(__name__).warning("security event not saved to the database (%s)", type(exc).__name__)
        _maybe_purge()
        if sev == "critical":
            _alert(kind, who, addr, text)
    except Exception:                                   # pragma: no cover
        pass


def retention_days():
    try:
        return max(7, min(3650, int(os.environ.get("SECURITY_EVENT_RETENTION_DAYS", "90") or 90)))
    except ValueError:
        return 90


def purge_old(days=None):
    """Delete table rows older than the retention period. Returns the number removed."""
    from datetime import timedelta
    from backend.utils.timeutil import now_ist
    cutoff = (now_ist() - timedelta(days=days or retention_days())).isoformat()
    with get_db() as conn:
        n = conn.execute("DELETE FROM security_events WHERE created_at < ?", (cutoff,)).rowcount
        conn.commit()
    return n


def _maybe_purge():
    global _last_purge
    if time.time() - _last_purge < 3600:
        return
    _last_purge = time.time()
    try:
        purge_old()
    except Exception:
        pass


def _alert(kind, who, addr, text):
    """At most one alert e-mail per kind per hour. Silent when mail is not configured."""
    now = time.time()
    if now - _alert_sent.get(kind, 0) < 3600:
        return
    _alert_sent[kind] = now
    to = os.environ.get("SECURITY_ALERT_EMAIL", "").strip() or os.environ.get("EMAIL_ADDRESS", "").strip()
    if not to or os.environ.get("SECURITY_ALERTS", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    try:
        from backend.config import SITE_NAME
        from backend.services.email_service import _send_email_async
        _send_email_async(to, "Security alert (%s) - %s" % (kind, SITE_NAME),
                          "A critical security event was recorded.\n\nType: %s\nWho: %s\nFrom IP: %s\nDetails: %s\n\n"
                          "Open Teacher > Security to review recent events. This message never contains passwords or tokens."
                          % (clean_value(kind, 60), who, addr, text))
    except Exception:
        pass


def recent(limit=200, kind=None, min_severity=None):
    order = {s: i for i, s in enumerate(SEVERITIES)}
    with get_db() as conn:
        try:
            rows = conn.execute("SELECT * FROM security_events ORDER BY id DESC LIMIT ?", (int(limit) * 3 if (kind or min_severity) else int(limit),)).fetchall()
        except Exception:
            return []
    out = []
    for r in rows:
        if kind and r["kind"] != kind:
            continue
        if min_severity and order.get(r["severity"], 0) < order.get(min_severity, 0):
            continue
        out.append(r)
        if len(out) >= limit:
            break
    return out

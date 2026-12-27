# -*- coding: utf-8 -*-
"""Failure counters, temporary lockouts and temporary IP blocks.

Storage is the SQLite table ``rate_limit_hits`` that already exists (bucket + timestamp), so nothing new has to be
installed and it works across PythonAnywhere's several worker processes. Account names are hashed in the bucket name,
so no e-mail address or username is ever stored here.

A lockout is TEMPORARY by design: it lifts itself when the oldest counted failure leaves the window.
Recovery for a real student who forgot the password is the normal e-mail OTP reset, which also clears the counter.
"""
import hashlib
import logging
import os
import time

from backend.db.connection import get_db

log = logging.getLogger(__name__)


def _int_env(name, default, low=1, high=100000):
    try:
        v = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return v if low <= v <= high else default


def cfg():
    """Read on every call so tests / .env edits take effect without a restart."""
    return {
        "login_fail_account": _int_env("LOGIN_MAX_FAILURES_ACCOUNT", 8),
        "login_fail_ip": _int_env("LOGIN_MAX_FAILURES_IP", 20),
        "login_window": _int_env("LOGIN_LOCKOUT_MINUTES", 15, 1, 1440) * 60,
        "teacher_fail": _int_env("TEACHER_LOGIN_MAX_FAILURES", 5),
        "block_threshold": _int_env("IP_BLOCK_STRIKES", 40),
        "block_window": _int_env("IP_BLOCK_WINDOW_MINUTES", 10, 1, 1440) * 60,
        "block_minutes": _int_env("IP_BLOCK_MINUTES", 15, 1, 1440),
    }


def key(value):
    """Stable, non-reversible bucket key for an account name / e-mail."""
    return hashlib.sha256((value or "").strip().lower().encode("utf-8", "ignore")).hexdigest()[:24]


def _count(bucket, window):
    try:
        with get_db() as conn:
            return conn.execute("SELECT COUNT(*) FROM rate_limit_hits WHERE bucket=? AND ts>?",
                                (bucket, time.time() - window)).fetchone()[0]
    except Exception as exc:
        log.error("throttle read failed (%s)", type(exc).__name__)
        return 0


def _oldest(bucket, window):
    try:
        with get_db() as conn:
            row = conn.execute("SELECT MIN(ts) FROM rate_limit_hits WHERE bucket=? AND ts>?",
                               (bucket, time.time() - window)).fetchone()
            return row[0]
    except Exception:
        return None


def hit(bucket):
    try:
        with get_db() as conn:
            conn.execute("INSERT INTO rate_limit_hits (bucket, ts) VALUES (?,?)", (bucket, time.time()))
            conn.commit()
    except Exception as exc:
        log.error("throttle write failed (%s)", type(exc).__name__)


def clear(bucket):
    try:
        with get_db() as conn:
            conn.execute("DELETE FROM rate_limit_hits WHERE bucket=?", (bucket,))
            conn.commit()
    except Exception as exc:
        log.error("throttle clear failed (%s)", type(exc).__name__)


# ---------------------------------------------------------------- login lockouts
def _acct_bucket(scope, ident):
    return "lf_acct_%s:%s" % (scope, key(ident))


def _ip_bucket(scope, ip):
    return "lf_ip_%s:%s" % (scope, ip or "unknown")


def lockout_status(scope, ident, ip):
    """-> (locked: bool, retry_after_seconds: int, why: 'account'|'ip'|'')."""
    c = cfg()
    limit_acct = c["teacher_fail"] if scope == "teacher" else c["login_fail_account"]
    for bucket, limit, why in ((_acct_bucket(scope, ident), limit_acct, "account"),
                               (_ip_bucket(scope, ip), c["login_fail_ip"], "ip")):
        if _count(bucket, c["login_window"]) >= limit:
            oldest = _oldest(bucket, c["login_window"]) or time.time()
            return True, max(1, int(oldest + c["login_window"] - time.time())), why
    return False, 0, ""


def record_login_failure(scope, ident, ip):
    hit(_acct_bucket(scope, ident))
    hit(_ip_bucket(scope, ip))


def clear_account_failures(scope, ident):
    clear(_acct_bucket(scope, ident))


def failures_for_account(scope, ident):
    return _count(_acct_bucket(scope, ident), cfg()["login_window"])


# ---------------------------------------------------------------- IP strikes / temporary block
_cache = {}          # ip -> (blocked, valid_until); keeps the guard to ~1 query per IP per 20 s per worker
_CACHE_TTL = 20


def _strike_bucket(ip):
    return "sec_strike:%s" % (ip or "unknown")


def add_strike(ip, weight=1):
    for _ in range(max(1, int(weight))):
        hit(_strike_bucket(ip))
    _cache.pop(ip, None)


def strikes(ip):
    c = cfg()
    return _count(_strike_bucket(ip), c["block_window"])


def is_blocked(ip):
    now = time.time()
    hit_ = _cache.get(ip)
    if hit_ and hit_[1] > now:
        return hit_[0]
    c = cfg()
    blocked = _count(_strike_bucket(ip), c["block_window"]) >= c["block_threshold"]
    _cache[ip] = (blocked, now + _CACHE_TTL)
    return blocked


def block_seconds():
    return cfg()["block_minutes"] * 60


def reset_cache():
    _cache.clear()

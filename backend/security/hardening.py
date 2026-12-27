# -*- coding: utf-8 -*-
"""Request-level hardening hooks. ``install(app)`` is called once from bootstrap (after the auth middleware).

Hooks, in the order they run:
  1. malformed_request_guard - null bytes, over-long URLs, Transfer-Encoding + Content-Length together
  2. host_allowlist          - optional ALLOWED_HOSTS list (Host-header attacks)
  3. ip_block_guard          - temporary block for an IP that collected too many abuse strikes
  4. origin_check            - state-changing requests must come from this site (extra layer next to the CSRF token)
  5. session_guard           - session age limits, browser-family binding, teacher credential binding
  after_request: abuse_monitor - counts 401/403/IDOR-style 404/abnormal API failures and raises events + strikes
"""
import hashlib
import hmac
import os
import re
import time
from urllib.parse import urlsplit

from flask import flash, jsonify, redirect, request, session, url_for

from backend.config import DEBUG_MODE
from backend.security import events, throttle

UNSAFE = ("POST", "PUT", "PATCH", "DELETE")
_SKIP = (None, "static", "manifest", "service_worker")
MAX_URL_LENGTH = 4096


def _wants_json():
    return request.path.startswith("/api/") or request.is_json or request.headers.get("X-Requested-With") == "fetch"


def _csv_env(name):
    return [x.strip().lower() for x in os.environ.get(name, "").split(",") if x.strip()]


def _refuse(status, message, code="refused"):
    if _wants_json():
        return jsonify({"ok": False, "error": {"code": code, "message": message}}), status
    from flask import render_template
    return render_template("error.html", code=status, message=message), status


# ------------------------------------------------------------------ 1. malformed requests
def malformed_request_guard():
    raw = request.environ.get("RAW_URI") or request.environ.get("REQUEST_URI") or request.full_path
    if "\x00" in request.path or "%00" in (raw or "").lower():
        events.log_event("malformed_request", "warning", "null byte in URL")
        throttle.add_strike(events.client_ip(), 2)
        return _refuse(400, "Bad request.", "bad_request")
    if len(request.url) > MAX_URL_LENGTH:
        events.log_event("malformed_request", "notice", "URL longer than %d" % MAX_URL_LENGTH)
        return _refuse(414, "The address is too long.", "uri_too_long")
    if request.headers.get("Transfer-Encoding") and request.headers.get("Content-Length"):
        events.log_event("malformed_request", "warning", "Transfer-Encoding together with Content-Length (smuggling pattern)")
        throttle.add_strike(events.client_ip(), 3)
        return _refuse(400, "Bad request.", "bad_request")
    return None


# ------------------------------------------------------------------ 2. host allow-list
def host_allowlist():
    allowed = _csv_env("ALLOWED_HOSTS")
    if not allowed:
        return None
    host = (request.host or "").split(":")[0].lower()
    if DEBUG_MODE and host in ("localhost", "127.0.0.1", "::1", "[::1]"):
        return None
    for pattern in allowed:
        if host == pattern or (pattern.startswith(".") and (host == pattern[1:] or host.endswith(pattern))):
            return None
    events.log_event("bad_host_header", "warning", "Host header not in ALLOWED_HOSTS: %s" % host[:80])
    throttle.add_strike(events.client_ip(), 2)
    return _refuse(400, "Invalid host.", "bad_host")


# ------------------------------------------------------------------ 3. temporary IP block
def ip_block_guard():
    if request.endpoint in _SKIP or request.path == "/api/v1/health":
        return None
    if session.get("is_teacher") and not session.get("impersonating"):
        return None                       # a logged-in teacher is never locked out by strangers behind the same address
    ip = events.client_ip()
    try:
        blocked = throttle.is_blocked(ip)
    except Exception:
        return None                       # fail open on a database error: availability over a best-effort block
    if not blocked:
        return None
    from flask import make_response
    r = make_response(*_refuse(429, "Too many suspicious requests from your network. Please wait a few minutes and try again.", "ip_blocked"))
    r.headers["Retry-After"] = str(throttle.block_seconds())
    return r


# ------------------------------------------------------------------ 4. Origin / Referer
def _origin_ok(value):
    host = request.host.lower()
    try:
        netloc = urlsplit(value).netloc.lower()
    except ValueError:
        return False
    if netloc == host:
        return True
    return netloc in _csv_env("TRUSTED_ORIGINS_HOSTS") or any(
        urlsplit(o).netloc.lower() == netloc for o in os.environ.get("TRUSTED_ORIGINS", "").split(",") if o.strip())


def origin_check():
    if request.method not in UNSAFE or request.endpoint in _SKIP:
        return None
    origin = request.headers.get("Origin")
    bad = False
    if origin is not None:
        bad = origin.lower() == "null" or not _origin_ok(origin)
    else:
        ref = request.headers.get("Referer")
        if ref:
            bad = not _origin_ok(ref)
    if not bad:
        return None
    events.log_event("origin_mismatch", "warning", "state-changing request from another origin: %s" % (origin or request.headers.get("Referer") or "")[:100])
    throttle.add_strike(events.client_ip(), 2)
    if _wants_json():
        return jsonify({"ok": False, "error": {"code": "bad_origin", "message": "Request origin not allowed."}}), 403
    flash("The request came from another website and was blocked.", "error")
    from backend.utils.helpers import safe_back
    return redirect(safe_back("index"))


# ------------------------------------------------------------------ 5. session guard
_BROWSERS = (("edg", "edge"), ("opr", "opera"), ("samsungbrowser", "samsung"), ("fxios", "firefox"), ("firefox", "firefox"),
             ("crios", "chrome"), ("chrome", "chrome"), ("safari", "safari"))


def ua_family():
    ua = (request.headers.get("User-Agent") or "").lower()
    for token, name in _BROWSERS:
        if token in ua:
            return name
    return "other" if ua else "none"


def _kill_session(reason, was_teacher):
    from backend.middleware.auth import revoke_current_session
    events.log_event("session_rejected", "warning", reason)
    revoke_current_session()
    session.clear()
    if _wants_json():
        return jsonify({"ok": False, "error": {"code": "session_ended", "message": "Session ended. Please log in again."}}), 401
    flash("Your session has ended. Please log in again.", "error")
    return redirect(url_for("teacher_login") if was_teacher else url_for("login"))


def _hours(name, default):
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def session_guard():
    if request.endpoint in _SKIP:
        return None
    is_teacher = bool(session.get("is_teacher"))
    if not (session.get("student_id") or is_teacher):
        return None
    now = int(time.time())
    if session.get("iat") is None:                       # sessions created before this upgrade are stamped once, not logged out
        session["iat"] = now
    max_hours = _hours("TEACHER_SESSION_MAX_HOURS", 168) if (is_teacher and not session.get("impersonating")) \
        else _hours("STUDENT_SESSION_MAX_HOURS", 24 * 30)
    if now - int(session["iat"]) > max_hours * 3600:
        return _kill_session("session older than %d hours" % max_hours, is_teacher)
    if os.environ.get("SESSION_BIND_BROWSER", "1").strip().lower() not in ("0", "false", "no", "off"):
        fam = ua_family()
        bound = session.get("ua")
        if bound is None:
            session["ua"] = fam
        elif bound != fam:
            throttle.add_strike(events.client_ip(), 3)
            return _kill_session("browser changed from %s to %s inside one session (possible cookie theft)" % (bound, fam), is_teacher)
    if is_teacher and not session.get("impersonating"):
        from backend.services.teacher_auth_service import credential_fingerprint
        current = credential_fingerprint()
        if not current:
            return _kill_session("teacher login is not configured any more", True)
        stamped = session.get("tsv")
        if stamped is None:
            session["tsv"] = current
        elif not hmac.compare_digest(str(stamped), current):
            return _kill_session("teacher credentials changed since this session started", True)
    return None


# ------------------------------------------------------------------ after_request: abuse monitor
def _signal(bucket, threshold, window):
    """Count one weak signal; True exactly when the count reaches ``threshold`` (so the event is logged once)."""
    throttle.hit(bucket)
    return throttle._count(bucket, window) == threshold


def abuse_monitor(resp):
    try:
        ep = request.endpoint
        if ep in _SKIP or request.path.startswith("/static/"):
            return resp
        code, ip = resp.status_code, events.client_ip()
        if code in (401, 403):
            throttle.add_strike(ip)
            if _signal("evt_unauth:%s:%s" % (ip, ep), 1, 60):          # at most one event per endpoint per minute
                events.log_event("unauthorized_request", "notice", "HTTP %d on %s %s" % (code, request.method, ep))
            if _signal("unauth_burst:%s" % ip, 25, 600):
                events.log_event("unauthorized_burst", "warning", "25 refused requests in 10 minutes")
        elif code == 302 and ep not in ("login", "teacher_login", "index", "logout", "teacher_logout") \
                and "login" in (resp.headers.get("Location") or "") and not (session.get("student_id") or session.get("is_teacher")):
            if _signal("unauth_302:%s" % ip, 30, 600):
                events.log_event("unauthorized_burst", "notice", "30 anonymous requests to protected pages in 10 minutes")
                throttle.add_strike(ip, 3)
        elif code == 404 and request.view_args and any(isinstance(v, int) for v in request.view_args.values()) \
                and (session.get("student_id") or session.get("is_teacher")):
            who = events.actor()
            if _signal("idor:%s" % who, 15, 300):
                events.log_event("idor_suspected", "warning", "15 not-found answers for numbered resources in 5 minutes (id guessing?)")
                throttle.add_strike(ip, 10)
        elif 400 <= code < 500 and code not in (404, 429) and request.path.startswith("/api/"):
            if _signal("apifail:%s" % ip, 60, 60):
                events.log_event("api_abnormal_pattern", "warning", "60 failed API calls in one minute")
                throttle.add_strike(ip, 10)
    except Exception:
        pass
    return resp


def install(app):
    """Guards 1-3 go to the FRONT of the before_request chain (they must run before CSRF / login handling);
    the Origin check and the session guard follow the existing hooks."""
    chain = app.before_request_funcs.setdefault(None, [])
    chain[0:0] = [malformed_request_guard, host_allowlist, ip_block_guard]
    app.before_request(origin_check)
    app.before_request(session_guard)
    app.after_request(abuse_monitor)

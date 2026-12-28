# -*- coding: utf-8 -*-
"""HTTPS redirect, CSRF protection and security headers."""

import os
import hmac
import secrets

from flask import flash, g, jsonify, redirect, request, session, url_for

from backend.config import CHAT_STATUS_API_URL, CHAT_STATUS_ENABLED, DEBUG_MODE, FORCE_HTTPS, HYBRID_API_URL, HYBRID_ENABLED
from backend.core import app
from backend.utils.helpers import safe_back


# Content-Security-Policy.
# * Scripts: only our own files, the cdnjs host, and inline <script> blocks that carry this request's
#   random nonce (templates write nonce="{{ csp_nonce() }}"). 'unsafe-inline' is gone for scripts, and
#   script-src-attr 'none' forbids inline event handlers (onclick=...): those became data-* attributes
#   handled by static/js/app.js. Injected markup therefore cannot run script.
# * Styles still allow inline style="" attributes (the templates use them for small layout tweaks);
#   that is a much smaller risk than inline scripts. Move them to CSS classes to remove it later.
# * Everything else is locked down: no plugins, no foreign <base>/forms/framing, only the hosts the
#   site really uses (Cloudinary images, cdnjs Font Awesome, Google Fonts, and the Email Sender API
#   that powers the public Contact form).
EMAIL_SENDER_ORIGIN = "https://email-sender-wy5o.onrender.com"


def _connect_src():
    # The Hybrid Question Bank page (teacher only) calls the Hybrid API straight from the browser, so that ONE origin is allowed.
    # The Chat Status Engine (Vercel) is called straight from the chat page, so that ONE origin is allowed - and only when enabled.
    from backend.services.camera_service import engine_url     # one place decides what CAMERA_ENGINE_URL means
    cam = engine_url()
    cam = " %s %s" % (cam, cam.replace("http", "ws", 1)) if cam else ""
    return "'self' https://res.cloudinary.com %s%s%s%s" % (EMAIL_SENDER_ORIGIN, (" " + HYBRID_API_URL) if HYBRID_ENABLED else "",
                             (" " + CHAT_STATUS_API_URL) if CHAT_STATUS_ENABLED else "", cam)


def build_csp(nonce):
    return "; ".join([
        "default-src 'self'",
        "script-src 'self' 'nonce-%s' https://cdnjs.cloudflare.com" % nonce,
        "script-src-attr 'none'",
        "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com https://fonts.googleapis.com",
        "font-src 'self' data: https://cdnjs.cloudflare.com https://fonts.gstatic.com",
        "img-src 'self' data: blob: https://res.cloudinary.com",
        "media-src 'self' blob:",
        "connect-src " + _connect_src(),
        "manifest-src 'self'",
        "worker-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self' %s" % EMAIL_SENDER_ORIGIN,
        "frame-ancestors 'self'",
    ] + (["upgrade-insecure-requests"] if (FORCE_HTTPS and not DEBUG_MODE) else []))


def csp_nonce():
    """One random nonce per request, shared by the templates and the CSP header."""
    n = getattr(g, "csp_nonce", None)
    if not n:
        n = g.csp_nonce = secrets.token_urlsafe(18)
    return n


app.jinja_env.globals["csp_nonce"] = csp_nonce


def get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


app.jinja_env.globals["csrf_token"] = get_csrf_token


def _is_local_host():
    host = (request.host or "").split(":")[0].lower()
    return host in ("localhost", "127.0.0.1", "[::1]", "::1")


@app.before_request
def enforce_https():
    if FORCE_HTTPS and not DEBUG_MODE and not request.is_secure and not _is_local_host():
        return redirect(request.url.replace("http://", "https://", 1), code=301)


@app.before_request
def csrf_protect():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    if request.endpoint in ("static", "api_chat_push_ack"):
        return None          # push-ack is called by the service worker: its signed token is the authentication
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRFToken") or ""
    expected = session.get("_csrf_token") or ""
    if expected and sent and hmac.compare_digest(sent, expected):
        return None
    from backend.security import events, throttle
    events.log_event("csrf_failed", "notice", "missing or wrong CSRF token on %s %s" % (request.method, request.endpoint))
    throttle.add_strike(events.client_ip())
    if request.path.startswith("/api/") or request.is_json:
        return jsonify({"ok": False, "error": "CSRF token missing or invalid."}), 400
    flash("Your session expired or the form was invalid. Please try again.", "error")
    return redirect(safe_back("index"))


def _hsts_value():
    """HSTS lifetime (seconds) from HSTS_MAX_AGE (default one year). HSTS_INCLUDE_SUBDOMAINS=1 adds includeSubDomains."""
    import os
    try:
        age = max(0, int(os.environ.get("HSTS_MAX_AGE", "31536000") or 31536000))
    except ValueError:
        age = 31536000
    sub = os.environ.get("HSTS_INCLUDE_SUBDOMAINS", "0").strip().lower() in ("1", "true", "yes", "on")
    return "max-age=%d%s" % (age, "; includeSubDomains" if sub else "")


@app.after_request
def add_security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    # Camera and microphone are allowed for this origin on the chat pages only (the one-way live camera feature); every other page, and every frame, gets none.
    media = "(self)" if request.path == "/chat" or request.path.startswith("/chat/") else "()"
    resp.headers.setdefault("Permissions-Policy",
                            "camera=%s, microphone=%s, geolocation=(), payment=(), usb=(), serial=(), bluetooth=(), interest-cohort=()" % (media, media))
    resp.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    if FORCE_HTTPS and request.is_secure:
        resp.headers.setdefault("Strict-Transport-Security", _hsts_value())
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if not request.path.startswith("/static/") and request.path not in ("/manifest.json", "/sw.js"):
        resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")   # private pages / API / media are never embeddable elsewhere
    resp.headers.setdefault("Content-Security-Policy", build_csp(csp_nonce()))
    return resp

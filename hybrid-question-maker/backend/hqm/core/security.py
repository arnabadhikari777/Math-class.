"""Request id, CORS, security headers and internal-secret authentication."""
from __future__ import annotations

import hmac
import logging
import re
import time
import uuid
from functools import wraps

from flask import Flask, current_app, g, request

from .errors import ApiError

log = logging.getLogger("hqm.request")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def require_internal_secret(view):
    """Protect service-to-service routes with the ``X-Internal-Secret`` header."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        expected = current_app.config["HQM_SETTINGS"].internal_api_secret
        supplied = request.headers.get("X-Internal-Secret", "")
        if not supplied or not hmac.compare_digest(supplied.encode(), expected.encode()):
            raise ApiError(401, "unauthorized", "Missing or invalid internal credentials")
        return view(*args, **kwargs)

    return wrapper


def register_request_hooks(app: Flask, settings, api_version: str) -> None:
    allowed = set(settings.allowed_origins)

    @app.before_request
    def _start():
        supplied = request.headers.get("X-Request-ID", "")
        g.request_id = supplied if _REQUEST_ID_RE.match(supplied) else uuid.uuid4().hex
        g.started = time.perf_counter()
        # CORS preflight is answered here, before routing / 405 handling.
        if request.method == "OPTIONS" and request.path.startswith("/api/"):
            from flask import make_response
            return make_response("", 204)

    @app.after_request
    def _finish(response):
        response.headers["X-Request-ID"] = getattr(g, "request_id", "-")
        response.headers["X-API-Version"] = api_version
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        origin = request.headers.get("Origin")
        if origin and request.path.startswith("/api/") and ("*" in allowed or origin in allowed):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Request-ID"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            response.headers["Access-Control-Expose-Headers"] = "X-Request-ID, X-API-Version"
            response.headers["Access-Control-Max-Age"] = "600"
        started = getattr(g, "started", None)
        log.info(
            "request",
            extra={
                "request_id": getattr(g, "request_id", None),
                "method": request.method,
                "path": request.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1) if started else None,
            },
        )
        return response

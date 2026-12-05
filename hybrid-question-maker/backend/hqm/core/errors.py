"""API error type, JSON envelope helpers and global error handlers."""
from __future__ import annotations

import logging
from typing import Any, Optional

from flask import Flask, g, jsonify
from werkzeug.exceptions import HTTPException

log = logging.getLogger("hqm.errors")

_HTTP_CODES = {
    400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
    405: "method_not_allowed", 413: "payload_too_large", 415: "unsupported_media_type",
    429: "too_many_requests",
}


class ApiError(Exception):
    """Raise anywhere in a route to return a clean JSON error."""

    def __init__(self, status: int, code: str, message: str, data: Optional[dict] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.data = status, code, message, data


def ok(data: Any = None, status: int = 200):
    return jsonify({"ok": True, "data": data}), status


def fail(status: int, code: str, message: str, data: Optional[dict] = None):
    body = {
        "ok": False,
        "error": {"code": code, "message": message, "request_id": getattr(g, "request_id", None)},
    }
    if data is not None:
        body["data"] = data
    return jsonify(body), status


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(ApiError)
    def _api_error(err: ApiError):
        return fail(err.status, err.code, err.message, err.data)

    @app.errorhandler(HTTPException)
    def _http_error(err: HTTPException):
        status = err.code or 500
        return fail(status, _HTTP_CODES.get(status, "http_error"), err.name)

    @app.errorhandler(Exception)
    def _unexpected(err: Exception):
        # Full detail goes to the (redacted) log only; the client gets a generic message.
        log.error("unhandled exception", exc_info=err)
        return fail(500, "internal_error", "Internal server error")

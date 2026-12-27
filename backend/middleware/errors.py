# -*- coding: utf-8 -*-
"""Error pages: 404, 500, 413."""

from flask import flash, jsonify, redirect, render_template, request, url_for

from backend.core import app


def _fetch_request():
    """Forms upgraded with fetch() send this header and expect JSON, never an HTML error page."""
    return request.headers.get("X-Requested-With") == "fetch"


def _api_request():
    return request.path.startswith("/api/") or request.is_json


def _error_response(code, message, error_code):
    """Same safe, short answer for every error: no stack trace, no file names, no internal detail."""
    if _api_request() or _fetch_request():
        return jsonify({"ok": False, "error": {"code": error_code, "message": message}}), code
    return render_template("error.html", code=code, message=message), code


@app.errorhandler(404)
def not_found(e):
    if _api_request():
        return jsonify({"ok": False, "error": {"code": "not_found", "message": "Not found."}}), 404
    return render_template("error.html", code=404, message="Page not found."), 404


@app.errorhandler(400)
def bad_request(e):
    return _error_response(400, "The request was not understood.", "bad_request")


@app.errorhandler(403)
def forbidden(e):
    return _error_response(403, "You do not have permission to do that.", "forbidden")


@app.errorhandler(405)
def method_not_allowed(e):
    resp, status = _error_response(405, "This action is not allowed here.", "method_not_allowed")
    try:
        from flask import make_response
        r = make_response(resp, status)
        allow = getattr(e, "valid_methods", None)
        if allow:
            r.headers["Allow"] = ", ".join(sorted(allow))
        return r
    except Exception:
        return resp, status


@app.errorhandler(429)
def too_many(e):
    return _error_response(429, "Too many requests. Please wait a moment and try again.", "rate_limited")


@app.errorhandler(Exception)
def unexpected_error(e):
    """Anything nobody planned for: logged in full on the SERVER, shown to the user as one short generic message."""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    from backend.config import DEBUG_MODE
    if DEBUG_MODE or app.config.get("TESTING") or app.config.get("PROPAGATE_EXCEPTIONS"):
        raise e
    app.logger.exception("unhandled error on %s %s", request.method, request.path)
    return server_error(e)

from backend.utils.helpers import safe_back  # noqa: E402


@app.errorhandler(500)
def server_error(e):
    if _fetch_request():
        return jsonify({"ok": False, "retryable": True,
                        "error": "Something went wrong on our side. Please try again in a moment."}), 500
    return render_template("error.html", code=500, message="Something went wrong on our side."), 500


@app.errorhandler(413)
def too_large(e):
    path = request.path or ""
    if path.startswith("/doubts") or path == "/profile/avatar":       # student picture uploads
        from backend.services import image_store
        msg = "That picture is too large. Please choose one smaller than %d MB." % image_store.max_mb()
        if _fetch_request():
            return jsonify({"ok": False, "error": msg, "field": "image", "retryable": False}), 413
        flash(msg, "error")
        return redirect(url_for("student_profile") if path == "/profile/avatar" else url_for("doubt_new"))
    if _api_request() or _fetch_request():
        return jsonify({"ok": False, "error": {"code": "too_large", "message": "The upload is too large."}}), 413
    flash("File is too large. Maximum size is 15 MB.", "error")
    return redirect(safe_back("upload_note"))

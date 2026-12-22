# -*- coding: utf-8 -*-
"""Teacher: Google connection and live class management."""
import hmac
import secrets
import time
from functools import wraps

from flask import abort, flash, redirect, render_template, request, session, url_for

from backend import config
from backend.core import app
from backend.middleware.auth import teacher_login_required
from backend.middleware.rate_limit import _rate_ok
from backend.services import google_meet
from backend.services import live_class_service as live
from backend.services.activity_service import log_activity

OAUTH_SESSION_KEY = "google_oauth_flow"
OAUTH_MAX_AGE = 600


def rate_limit(name, limit, window_seconds):
    """Like the shared limiter, but returns to the list page (these URLs are POST-only)."""
    def deco(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if not _rate_ok(name, limit, window_seconds):
                flash("Too many attempts. Please wait a few minutes and try again.", "error")
                return redirect(url_for("teacher_live_classes"))
            return f(*args, **kwargs)
        return wrapper
    return deco


def _page(form=None, status_code=200):
    return render_template(
        "teacher/live_classes.html", groups=live.teacher_groups(), google=google_meet.status(),
        form=form or {"duration": live.DEFAULT_DURATION}, request_key=secrets.token_urlsafe(24),
        access_type=config.GOOGLE_MEET_ACCESS_TYPE), status_code


@app.route("/teacher/live-classes")
@teacher_login_required
def teacher_live_classes():
    return _page()


@app.route("/teacher/live-classes/create", methods=["POST"])
@teacher_login_required
@rate_limit("live_create", 30, 600)
def teacher_live_create():
    try:
        class_id, created = live.create(live.clean_form(request.form), request.form.get("request_key", ""))
    except (live.LiveClassError, google_meet.MeetError) as exc:
        flash(getattr(exc, "message", str(exc)), "error")
        return _page(request.form)
    if created:
        log_activity("teacher", "live_class_created", "id=%d" % class_id)
        flash("Live class created." + (" TEST MODE: no real Google Meet was made." if config.GOOGLE_MEET_MOCK else ""),
              "success")
    else:
        flash("This class already exists, so no second Meet was created.", "info")
    return redirect(url_for("teacher_live_detail", class_id=class_id))


@app.route("/teacher/live-classes/<int:class_id>")
@teacher_login_required
def teacher_live_detail(class_id):
    live.sync_completed()
    item = live.get(class_id)
    if item is None:
        abort(404)
    return render_template("teacher/live_class_detail.html", c=item, google=google_meet.status())


@app.route("/teacher/live-classes/<int:class_id>/edit", methods=["POST"])
@teacher_login_required
def teacher_live_edit(class_id):
    try:
        live.update(class_id, live.clean_form(request.form))
        log_activity("teacher", "live_class_updated", "id=%d" % class_id)
        flash("Class updated. The Meet link is unchanged.", "success")
    except live.LiveClassError as exc:
        flash(str(exc), "error")
    return redirect(url_for("teacher_live_detail", class_id=class_id))


def _finish(class_id, action, done_text, warning_text):
    try:
        warning = action(class_id)
    except live.LiveClassError as exc:
        flash(str(exc), "error")
    else:
        log_activity("teacher", "live_class_" + action.__name__, "id=%d" % class_id)
        if warning:
            flash("%s %s %s" % (done_text, warning_text, warning), "error")
        else:
            flash(done_text, "success")
    return redirect(url_for("teacher_live_detail", class_id=class_id))


@app.route("/teacher/live-classes/<int:class_id>/cancel", methods=["POST"])
@teacher_login_required
def teacher_live_cancel(class_id):
    return _finish(class_id, live.cancel, "Class cancelled.", "Google Meet could not be updated:")


@app.route("/teacher/live-classes/<int:class_id>/end", methods=["POST"])
@teacher_login_required
def teacher_live_end(class_id):
    return _finish(class_id, live.end, "Class ended.", "The Meet call may still be running, end it inside Meet:")


@app.route("/teacher/live-classes/<int:class_id>/meet-status", methods=["POST"])
@teacher_login_required
@rate_limit("live_status", 30, 600)
def teacher_live_meet_status(class_id):
    item = live.get(class_id)
    if item is None:
        abort(404)
    try:
        space = google_meet.get_space(item["space_name"])
        flash("Google Meet: %s. Access type: %s." % (
            "a call is running" if space.get("activeConference") else "no call is running",
            (space.get("config") or {}).get("accessType", "unknown")), "info")
    except google_meet.MeetError as exc:
        flash(exc.message, "error")
    return redirect(url_for("teacher_live_detail", class_id=class_id))


# ------------------------------------------------------------------ Google connection
@app.route("/teacher/google/connect", methods=["POST"])
@teacher_login_required
@rate_limit("google_connect", 10, 600)
def teacher_google_connect():
    if config.GOOGLE_MEET_MOCK:
        flash("Test mode is on: no Google account is used.", "info")
        return redirect(url_for("teacher_live_classes"))
    try:
        url, state, verifier = google_meet.authorization_url()
    except google_meet.MeetError as exc:
        flash(exc.message, "error")
        return redirect(url_for("teacher_live_classes"))
    session[OAUTH_SESSION_KEY] = {"state": state, "verifier": verifier, "at": time.time()}
    return redirect(url)


@app.route("/teacher/google/callback")
@teacher_login_required
def teacher_google_callback():
    flow = session.pop(OAUTH_SESSION_KEY, None) or {}   # single use
    state = request.args.get("state", "")
    if (not flow.get("state") or not hmac.compare_digest(state.encode(), flow["state"].encode())
            or time.time() - flow.get("at", 0) > OAUTH_MAX_AGE):
        flash("The Google sign-in link was invalid or expired. Please press Connect again.", "error")
    elif request.args.get("error") or not request.args.get("code"):
        flash("Google sign-in was cancelled.", "error")
    else:
        try:
            google_meet.exchange_code(request.args["code"], flow["verifier"])
            log_activity("teacher", "google_connected", "")
            flash("Google account connected.", "success")
        except google_meet.MeetError as exc:
            flash(exc.message, "error")
    return redirect(url_for("teacher_live_classes"))


@app.route("/teacher/google/disconnect", methods=["POST"])
@teacher_login_required
def teacher_google_disconnect():
    google_meet.disconnect()
    log_activity("teacher", "google_disconnected", "")
    flash("Google account disconnected.", "success")
    return redirect(url_for("teacher_live_classes"))

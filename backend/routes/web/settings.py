# -*- coding: utf-8 -*-
"""Student Settings Centre (/settings): account, privacy, notifications, AI, language, appearance, password &
security, profile-editing status, storage. Every write is validated on the server (backend/services/settings_service)
and is refused while a teacher is "viewing as" the student."""
from flask import abort, flash, redirect, render_template, request, session, url_for
from backend.security import events, throttle
from backend.security.passwords import hash_password, verify_password

from backend.ai import provider
from backend.core import app
from backend.db.connection import get_db
from backend.middleware.auth import revoke_current_session, student_login_required
from backend.middleware.rate_limit import rate_limit
from backend.services import chat_service as chat
from backend.services import ai_memory, profile_service, qdrant_store, settings_service
from backend.utils.api_response import fail, ok, student_api
from backend.utils.validators import validate_password_strength


def _readonly():
    return bool(session.get("impersonating"))


def _go(section=""):
    return redirect(url_for("student_settings") + ("#" + section if section else ""))


@app.route("/settings")
@student_login_required
def student_settings():
    sid = session["student_id"]
    with get_db() as conn:
        student = conn.execute(
            "SELECT id, name, username, email, mobile, class_name, roll, profile_image_url FROM students WHERE id=?",
            (sid,)).fetchone()
        prefs = settings_service.get(conn, sid)
        can_edit = profile_service.editing_enabled(conn, sid)
        doubt_images = conn.execute("SELECT COUNT(*) FROM doubts WHERE student_id=? AND image_url IS NOT NULL "
                                    "AND image_url<>''", (sid,)).fetchone()[0]
    return render_template("student/settings.html", student=student, prefs=prefs, can_edit_profile=can_edit,
                           chat_public=chat.get_privacy(sid), readonly=_readonly(),
                           ai_choices=provider.student_choices(), doubt_images=doubt_images,
                           chats_stored=ai_memory.index_all() and ai_memory.globally_enabled() and qdrant_store.enabled())


@app.route("/settings/save/<section>", methods=["POST"])
@student_login_required
@rate_limit("settings_save", 60, 3600)
def student_settings_save(section):
    keys = settings_service.SECTIONS.get(section)
    if keys is None:
        abort(404)
    if _readonly():
        flash("Settings cannot be changed while viewing as a student.", "error")
        return _go(section)
    changes = {}
    for key in keys:
        kind = settings_service.SCHEMA[key][0]
        changes[key] = (request.form.get(key) == "1") if kind == settings_service.BOOL else request.form.get(key, "")
    if "ai_default_choice" in changes and changes["ai_default_choice"] and \
            changes["ai_default_choice"] not in {c["id"] for c in provider.student_choices()}:
        flash("That AI is not available.", "error")
        return _go(section)
    try:
        with get_db() as conn:
            saved = settings_service.update(conn, session["student_id"], changes)
            if section == "autoreply":
                profile_service.audit(conn, "student", session.get("student_name") or "", "ai_memory_consent",
                                      session["student_id"], "memory=%s auto_reply=%s" % (
                                          saved["ai_chat_memory"], saved["chat_ai_auto_reply"]),
                                      (request.remote_addr or "")[:64])
            conn.commit()
    except settings_service.SettingsError as e:
        flash(str(e), "error")
        return _go(section)
    if section == "autoreply" and changes.get("chat_ai_auto_reply") and not changes.get("ai_chat_memory"):
        flash("AI Auto Reply stays OFF: it needs permission to use your chats (first switch).", "error")
        return _go(section)
    flash("Settings saved.", "success")
    return _go(section)


@app.route("/api/student/settings", methods=["GET", "POST", "PATCH"])
@student_api
def student_settings_api():
    """JSON access for the page itself (e.g. the theme button saves the choice)."""
    sid = session["student_id"]
    if request.method == "GET":
        with get_db() as conn:
            return ok(settings_service.get(conn, sid))
    if _readonly():
        return fail("forbidden", "Not available while viewing as a student.", 403)
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not body:
        return fail("invalid_param", "Send a JSON object of settings.")
    try:
        with get_db() as conn:
            data = settings_service.update(conn, sid, body)
            conn.commit()
    except settings_service.SettingsError as e:
        return fail("invalid_param", str(e))
    return ok(data)


@app.route("/settings/password", methods=["POST"])
@student_login_required
@rate_limit("settings_password", 6, 900)
def student_change_password():
    if _readonly():
        flash("Not available while viewing as a student.", "error")
        return _go("security")
    sid = session["student_id"]
    current, new, confirm = (request.form.get(k, "") for k in ("current_password", "new_password", "confirm_password"))
    if new != confirm:
        flash("The two new passwords do not match.", "error")
        return _go("security")
    if new == current:
        flash("Choose a password different from the current one.", "error")
        return _go("security")
    problem = validate_password_strength(new)
    if problem:
        flash(problem, "error")
        return _go("security")
    with get_db() as conn:
        row = conn.execute("SELECT password_hash, session_version FROM students WHERE id=?", (sid,)).fetchone()
        locked, wait, _why = throttle.lockout_status("pwchange", str(sid), events.client_ip())
        if locked:
            events.log_event("password_change_locked", "warning", "too many wrong current-password attempts")
            flash("Too many wrong attempts. Please wait about %d minute(s) and try again." % max(1, wait // 60), "error")
            return _go("security")
        if not row or not verify_password(row["password_hash"], current):
            throttle.record_login_failure("pwchange", str(sid), events.client_ip())
            events.log_event("password_change_failed", "notice", "wrong current password")
            flash("Your current password is not correct.", "error")
            return _go("security")
        version = (row["session_version"] or 0) + 1
        conn.execute("UPDATE students SET password_hash=?, session_version=? WHERE id=?",
                     (hash_password(new), version, sid))
        profile_service.audit(conn, "student", session.get("student_name") or "", "student_password_changed", sid,
                              "changed by the student; other devices logged out", (request.remote_addr or "")[:64])
        conn.commit()
    session["sv"] = version                 # this device stays logged in, every other device is logged out
    flash("Password changed. Other devices have been logged out.", "success")
    return _go("security")


@app.route("/settings/logout-everywhere", methods=["POST"])
@student_login_required
@rate_limit("settings_logout_all", 6, 900)
def student_logout_everywhere():
    if _readonly():
        flash("Not available while viewing as a student.", "error")
        return _go("security")
    sid = session["student_id"]
    with get_db() as conn:
        conn.execute("UPDATE students SET session_version=COALESCE(session_version,0)+1 WHERE id=?", (sid,))
        profile_service.audit(conn, "student", session.get("student_name") or "", "student_logout_everywhere", sid, "",
                              (request.remote_addr or "")[:64])
        conn.commit()
    revoke_current_session()
    session.clear()
    flash("You have been logged out on every device. Please log in again.", "success")
    return redirect(url_for("index"))

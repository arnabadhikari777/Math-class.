# -*- coding: utf-8 -*-
"""Teacher side of the existing chat: pages (/teacher/chat) and JSON API (/api/teacher-chat/...).

The message, attachment, receipt, typing, edit and delete endpoints are the SAME view functions the students use
(backend/routes/web/chat.py). They are registered a second time behind the teacher check, with ``g.chat_me`` set to the
teacher's chat identity, so chat_service still verifies that "me" belongs to the conversation: the teacher can only
reach the teacher's own conversations, never a chat between two students.

The API lives under /api/ so CSRF, expired-session and error answers are JSON, exactly like the student API.
"""
import time
from functools import wraps

from flask import abort, flash, g, redirect, render_template, request, session, url_for

from backend import config
from backend.core import app
from backend.middleware.auth import teacher_login_required
from backend.services import chat_service as chat
from backend.services import teacher_chat, teacher_identity
from backend.utils.api_response import fail, ok, teacher_api

API = "/api/teacher-chat"
HEARTBEAT_EVERY = 20


@app.before_request
def teacher_chat_heartbeat():
    """A signed-in teacher counts as "online" for students, like students do (one cheap write per ~20 s)."""
    if not session.get("is_teacher") or session.get("student_id") \
            or request.endpoint in (None, "static", "manifest", "service_worker"):
        return None
    if time.time() - (session.get("_chat_ls") or 0) < HEARTBEAT_EVERY:
        return None
    session["_chat_ls"] = time.time()
    try:
        me = teacher_chat.existing_teacher_id()
        if me is not None:
            chat.touch(me)
    except Exception:            # presence must never break a page
        app.logger.exception("teacher chat heartbeat failed")
    return None


@app.before_request
def protect_teacher_chat_identity():
    """The reserved chat row is not a student: it can't be opened, edited, archived, deleted or impersonated."""
    args = request.view_args or {}
    target = args.get("student_id", args.get("sid"))
    if target is None or not session.get("is_teacher"):
        return None
    if target == teacher_chat.existing_teacher_id():
        abort(404)
    return None


# ------------------------------------------------------------------ pages
def _page(cid, tab):
    return render_template("teacher/chat.html", conv_id=cid, tab=tab, me=teacher_chat.teacher_id(),
                           max_image_mb=config.CHAT_MAX_IMAGE_SIZE_MB, max_video_mb=config.CHAT_MAX_VIDEO_SIZE_MB)


@app.route("/teacher/chat")
@teacher_login_required
def teacher_chat_home():
    return _page(None, request.args.get("tab", "chats"))


@app.route("/teacher/chat/<int:cid>")
@teacher_login_required
def teacher_chat_room(cid):
    if not chat.can_open(teacher_chat.teacher_id(), cid):
        abort(404)
    return _page(cid, "chats")


@app.route("/teacher/chat/profile", methods=["GET", "POST"])
@teacher_login_required
def teacher_chat_profile():
    identity = teacher_identity.current()
    if request.method == "POST":
        picture = request.files.get("picture")
        chosen = bool(picture and picture.filename)
        try:
            teacher_identity.save(
                request.form.get("name"), request.form.get("font"),
                filename=picture.filename if chosen else None,
                data=picture.stream.read(teacher_identity.MAX_AVATAR_BYTES + 1) if chosen else None,
                remove_picture=request.form.get("remove_picture") == "1")
        except teacher_identity.IdentityError as exc:
            flash(str(exc), "error")
            identity.update(name=request.form.get("name", "")[:80])      # keep what was typed
            if request.form.get("font") in teacher_identity.FONTS:
                identity["name_font"] = request.form["font"]
        else:
            flash("Chat profile saved. Students see it now.", "success")
            return redirect(url_for("teacher_chat_profile"))
    return render_template("teacher/chat_profile.html", identity=identity, fonts=teacher_identity.FONTS,
                           default_name=teacher_identity.DEFAULT_NAME, name_max=teacher_identity.NAME_MAX,
                           max_mb=teacher_identity.MAX_AVATAR_BYTES // (1024 * 1024))


# ------------------------------------------------------------------ JSON API: teacher-only answers
def _as_teacher(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        g.chat_me = teacher_chat.teacher_id()
        return view(*args, **kwargs)
    return teacher_api(wrapper)


@app.route(API + "/people")
@_as_teacher
def teacher_api_chat_people():
    try:
        page = int(request.args.get("page", 1))
    except ValueError:
        page = 1
    people, has_next = teacher_chat.list_students(g.chat_me, request.args.get("q", ""), page)
    return ok({"people": people, "has_next": has_next})


@app.route(API + "/start", methods=["POST"])
@_as_teacher
def teacher_api_chat_start():
    data = request.get_json(silent=True) or {}
    try:
        student_id = int(data.get("student_id") or 0)
    except (TypeError, ValueError):
        return fail("bad_request", "Invalid request.", 400)
    try:
        return ok({"conversation_id": teacher_chat.start(g.chat_me, student_id)})
    except chat.ChatError as exc:
        return fail(exc.code, exc.message, exc.status)


# ------------------------------------------------------------------ JSON API: shared with students
SHARED = ("api_chat_summary", "api_chat_chats", "api_chat_messages", "api_chat_attachment", "api_chat_edit",
          "api_chat_edit_history", "api_chat_hide", "api_chat_delete", "api_chat_file", "api_chat_video",
          "api_chat_poll", "api_chat_seen", "api_chat_status_token", "api_chat_receipt_events", "api_chat_typing",
          "api_chat_clear")


def _register_shared():
    rules = [r for r in app.url_map.iter_rules() if r.endpoint in SHARED]
    for rule in rules:
        student_view = app.view_functions[rule.endpoint]
        app.add_url_rule(API + rule.rule[len("/api/chat"):], "teacher_" + rule.endpoint,
                         _as_teacher(student_view.__wrapped__),          # __wrapped__ = without the student check
                         methods=rule.methods - {"HEAD", "OPTIONS"})


_register_shared()

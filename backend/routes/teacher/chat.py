# -*- coding: utf-8 -*-
"""Teacher-side access to the existing Chat System.

Uses the same tables, message storage, attachments, receipts and status engine as
student chat. The teacher is represented by a system student identity created in
migration 027. All write/read checks still require membership in the conversation;
teacher APIs are protected with teacher_api / teacher_login_required (not by
stripping student auth from the student endpoints).
"""
import os
import time

from flask import render_template, request, send_file, session

from backend import config
from backend.core import app
from backend.middleware.auth import teacher_login_required
from backend.services import chat_clear, chat_files
from backend.services import chat_service as chat
from backend.services import chat_status_token
from backend.services import image_store
from backend.utils.api_response import fail, ok, teacher_api

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
HEARTBEAT_EVERY = 20


def _me():
    return chat.teacher_chat_id()


def _wrap(fn):
    try:
        return fn()
    except chat.ChatError as exc:
        return fail(exc.code, exc.message, exc.status)


def _int(name, default=0):
    try:
        return max(0, int(request.args.get(name) or default))
    except (TypeError, ValueError):
        return default


def _reply_id(raw):
    if raw in (None, "", 0):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise chat.ChatError("bad_reply", "You can't reply to that message.", 400)


def _page(cid, tab):
    me = _me()
    return render_template(
        "teacher/teacher_chat.html",
        conv_id=cid,
        tab=tab or "chats",
        me=me,
        max_image_mb=config.CHAT_MAX_IMAGE_SIZE_MB,
        max_video_mb=config.CHAT_MAX_VIDEO_SIZE_MB,
    )


@app.route("/teacher/chat")
@teacher_login_required
def teacher_chat():
    return _page(None, request.args.get("tab", "chats"))


@app.route("/teacher/chat/<int:cid>")
@teacher_login_required
def teacher_chat_room(cid):
    me = _me()
    if not chat.can_open(me, cid):
        return _page(None, "chats")
    return _page(cid, "chats")


@app.before_request
def teacher_chat_heartbeat():
    """Keep Sir online while the teacher is using teacher chat pages/API."""
    if not session.get("is_teacher") or session.get("impersonating"):
        return None
    path = request.path or ""
    if not (path.startswith("/teacher/chat") or path.startswith("/api/teacher/chat")):
        return None
    last = session.get("_tchat_ls") or 0
    if time.time() - last < HEARTBEAT_EVERY:
        return None
    session["_tchat_ls"] = time.time()
    try:
        chat.touch(_me())
    except Exception:
        app.logger.exception("teacher chat heartbeat failed")
    return None


# ------------------------------------------------------------------ JSON API (teacher-authenticated)

@app.route("/api/teacher/chat/summary")
@teacher_api
def api_teacher_chat_summary():
    return ok(chat.summary(_me(), readonly=False))


@app.route("/api/teacher/chat/chats")
@teacher_api
def api_teacher_chat_chats():
    me = _me()
    items = chat.chat_list(me, readonly=False)
    return ok({
        "chats": items,
        "requests": [],
        "privacy_public": True,
        "readonly": False,
    })


@app.route("/api/teacher/chat/people")
@teacher_api
def api_teacher_chat_people():
    try:
        page = int(request.args.get("page", 1))
    except ValueError:
        page = 1
    people, has_next = chat.list_people_for_teacher(request.args.get("q", ""), page)
    return ok({"people": people, "has_next": has_next})


@app.route("/api/teacher/chat/start", methods=["POST"])
@teacher_api
def api_teacher_chat_start():
    data = request.get_json(silent=True) or {}

    def run():
        cid = chat.start_as_teacher(int(data.get("student_id") or 0))
        return ok({"conversation_id": cid})
    return _wrap(run)


@app.route("/api/teacher/chat/c/<int:cid>/messages", methods=["GET", "POST"])
@teacher_api
def api_teacher_chat_messages(cid):
    me = _me()
    if request.method == "GET":
        return _wrap(lambda: ok(chat.history(me, cid, _int("before") or None, False)))
    data = request.get_json(silent=True) or {}

    def run():
        msg, created = chat.send_text(
            me, cid, str(data.get("uuid", "")), str(data.get("body", "")),
            _reply_id(data.get("reply_to")),
        )
        return ok({"message": msg, "created": created}, status=201 if created else 200)
    return _wrap(run)


@app.route("/api/teacher/chat/c/<int:cid>/attachments", methods=["POST"])
@teacher_api
def api_teacher_chat_attachment(cid):
    me = _me()
    f = request.files.get("file")
    if f is None or not f.filename:
        return fail("empty", "Please choose a file first.", 400)
    is_video = chat_files.video_extension(f.filename) is not None
    head = f.stream.read(16)
    f.stream.seek(0)
    is_image = image_store.detect_type(head) is not None
    declared = (f.mimetype or "").lower()
    major = "video/" if is_video else "image/" if is_image else None
    if major and declared not in ("", "application/octet-stream") and not declared.startswith(major):
        return fail("bad_file", "The file type does not match its content.", 400)
    limit = config.CHAT_MAX_IMAGE_SIZE_MB * 1024 * 1024 if is_image else MAX_UPLOAD_BYTES
    data = None if is_video else f.read(limit + 1)

    def run():
        if data is not None and len(data) > limit:
            raise chat.ChatError("too_large", "The file is larger than %d MB." % (limit // (1024 * 1024)), 413)
        msg, created = chat.send_attachment(
            me, cid, request.form.get("uuid", ""), f.filename, data,
            request.form.get("body", ""), _reply_id(request.form.get("reply_to")),
            stream=f.stream if is_video else None,
        )
        return ok({"message": msg, "created": created}, status=201 if created else 200)
    return _wrap(run)


@app.route("/api/teacher/chat/messages/<int:message_id>/edit", methods=["POST"])
@teacher_api
def api_teacher_chat_edit(message_id):
    data = request.get_json(silent=True) or {}

    def run():
        return ok({"message": chat.edit_message(_me(), message_id, str(data.get("body", "")))})
    return _wrap(run)


@app.route("/api/teacher/chat/messages/<int:message_id>/history")
@teacher_api
def api_teacher_chat_edit_history(message_id):
    return _wrap(lambda: ok({"edits": chat.edit_history(_me(), message_id)}))


@app.route("/api/teacher/chat/messages/<int:message_id>/hide", methods=["POST"])
@teacher_api
def api_teacher_chat_hide(message_id):
    def run():
        chat.hide_for_me(_me(), message_id)
        return ok({"id": message_id})
    return _wrap(run)


@app.route("/api/teacher/chat/messages/<int:message_id>/delete", methods=["POST"])
@teacher_api
def api_teacher_chat_delete(message_id):
    def run():
        chat.delete_for_everyone(_me(), message_id)
        return ok({"id": message_id})
    return _wrap(run)


@app.route("/api/teacher/chat/messages/<int:message_id>/file")
@teacher_api
def api_teacher_chat_file(message_id):
    try:
        path, name, mime = chat.file_for_download(_me(), message_id)
    except chat.ChatError as exc:
        return fail(exc.code, exc.message, exc.status)
    if not os.path.isfile(path):
        return fail("not_found", "File not found.", 404)
    resp = send_file(path, mimetype=mime, as_attachment=True, download_name=name)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@app.route("/api/teacher/chat/messages/<int:message_id>/video")
@teacher_api
def api_teacher_chat_video(message_id):
    try:
        path, name, mime = chat.file_for_download(_me(), message_id)
    except chat.ChatError as exc:
        return fail(exc.code, exc.message, exc.status)
    if not mime.startswith("video/") or not os.path.isfile(path):
        return fail("not_found", "Video not found.", 404)
    resp = send_file(path, mimetype=mime, download_name=name, conditional=True)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


@app.route("/api/teacher/chat/c/<int:cid>/poll")
@teacher_api
def api_teacher_chat_poll(cid):
    return _wrap(lambda: ok(chat.poll(_me(), cid, _int("after"), request.args.get("since"), False)))


@app.route("/api/teacher/chat/c/<int:cid>/seen", methods=["POST"])
@teacher_api
def api_teacher_chat_seen(cid):
    data = request.get_json(silent=True) or {}
    try:
        upto = int(data.get("upto") or 0) or None
    except (TypeError, ValueError):
        upto = None
    return _wrap(lambda: ok({"updated": chat.mark_seen(_me(), cid, upto)}))


@app.route("/api/teacher/chat/c/<int:cid>/typing", methods=["POST"])
@teacher_api
def api_teacher_chat_typing(cid):
    data = request.get_json(silent=True) or {}

    def run():
        chat.set_typing(_me(), cid, bool(data.get("typing")))
        return ok({})
    return _wrap(run)


@app.route("/api/teacher/chat/c/<int:cid>/receipt-events", methods=["POST"])
@teacher_api
def api_teacher_chat_receipt_events(cid):
    data = request.get_json(silent=True) or {}
    action = str(data.get("action", ""))
    ids = data.get("ids") if isinstance(data.get("ids"), list) else []
    return _wrap(lambda: ok({"events": chat.receipt_events(_me(), cid, action, ids)}))


@app.route("/api/teacher/chat/status-token")
@teacher_api
def api_teacher_chat_status_token():
    cfg = chat_status_token.public_config()
    if not cfg.get("enabled"):
        return ok({"enabled": False})
    try:
        token, ttl = chat_status_token.status_token(_me(), False)
    except Exception:
        app.logger.exception("teacher chat status token failed")
        return ok({"enabled": False})
    body, status = ok(dict(cfg, token=token, expires_in=ttl, readonly=False))
    body.headers["Cache-Control"] = "no-store"
    return body, status


@app.route("/api/teacher/chat/c/<int:cid>/clear", methods=["POST"])
@teacher_api
def api_teacher_chat_clear(cid):
    data = request.get_json(silent=True) or {}
    upto = data.get("upto")
    if upto is not None and (type(upto) is not int or upto < 0):
        return fail("bad_request", "Invalid request.", 400)

    def run():
        result = chat_clear.clear(_me(), cid, upto)
        batch_id = result.pop("batch_id")
        body, status = ok(result)
        if batch_id:
            body.call_on_close(lambda: chat_clear.ensure_backup(batch_id))
        return body, status
    return _wrap(run)

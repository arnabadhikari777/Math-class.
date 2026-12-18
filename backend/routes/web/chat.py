# -*- coding: utf-8 -*-
"""Chat pages (/chat, /chat/<id>), the privacy Settings page (/settings) and the JSON API (/api/chat/...).

All the real work is in backend/services/chat_service.py. A teacher who is "viewing as" a student
gets a READ-ONLY chat: nothing is marked delivered/seen, no heartbeat, nothing can be sent.
"""
import os
import time

from flask import abort, flash, redirect, render_template, request, send_file, session, url_for

from backend.core import app
from backend.middleware.auth import student_login_required
from backend.services import chat_service as chat
from backend.services import chat_status_token
from backend.utils.api_response import fail, ok, student_api

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
HEARTBEAT_EVERY = 20   # seconds between "I am online" database writes per student


def _readonly():
    return bool(session.get("impersonating"))


def _wrap(fn):
    """Run a service call and turn ChatError into the project's JSON error envelope."""
    try:
        return fn()
    except chat.ChatError as exc:
        return fail(exc.code, exc.message, exc.status)


@app.before_request
def chat_heartbeat():
    """Every page / poll of a logged-in student counts as 'online' (one cheap write per ~20 s)."""
    sid = session.get("student_id")
    if not sid or _readonly() or request.endpoint in (None, "static", "manifest", "service_worker"):
        return None
    last = session.get("_chat_ls") or 0
    if time.time() - last < HEARTBEAT_EVERY:
        return None
    session["_chat_ls"] = time.time()
    try:
        chat.touch(sid)
    except Exception:            # presence must never break a page
        app.logger.exception("chat heartbeat failed")
    return None


# ------------------------------------------------------------------ pages
@app.route("/chat")
@student_login_required
def chat_home():
    return render_template("student/chat.html", conv_id=None, readonly=_readonly(),
                           tab=request.args.get("tab", "chats"))


@app.route("/chat/<int:cid>")
@student_login_required
def chat_room(cid):
    if not chat.can_open(session["student_id"], cid):
        abort(404)
    return render_template("student/chat.html", conv_id=cid, readonly=_readonly(), tab="chats")


@app.route("/settings/chat-privacy", methods=["POST"])
@student_login_required
def student_settings_chat_privacy():
    choice = request.form.get("privacy", "")
    if choice not in ("public", "private"):
        flash("Please choose Public or Private.", "error")
    else:
        chat.set_privacy(session["student_id"], choice == "public")
        flash("Your chat account is now %s." % choice, "success")
    return redirect(url_for("student_settings") + "#chat")


# ------------------------------------------------------------------ JSON API
@app.route("/api/chat/summary")
@student_api
def api_chat_summary():
    return ok(chat.summary(session["student_id"], _readonly()))


@app.route("/api/chat/chats")
@student_api
def api_chat_chats():
    me = session["student_id"]
    items = chat.chat_list(me, _readonly())
    return ok({"chats": items, "requests": chat.incoming_requests(me), "privacy_public": chat.get_privacy(me),
               "readonly": _readonly()})


@app.route("/api/chat/people")
@student_api
def api_chat_people():
    try:
        page = int(request.args.get("page", 1))
    except ValueError:
        page = 1
    people, has_next = chat.list_people(session["student_id"], request.args.get("q", ""), page)
    return ok({"people": people, "has_next": has_next})


def _write_guard():
    return fail("readonly", "Read-only while viewing as a student.", 403) if _readonly() else None


@app.route("/api/chat/start", methods=["POST"])
@student_api
def api_chat_start():
    blocked = _write_guard()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}
    return _wrap(lambda: ok({"conversation_id": chat.start(session["student_id"], int(data.get("student_id") or 0))}))


@app.route("/api/chat/requests", methods=["POST"])
@student_api
def api_chat_request_send():
    blocked = _write_guard()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}

    def run():
        chat.send_request(session["student_id"], int(data.get("student_id") or 0))
        return ok({"sent": True}, status=201)
    return _wrap(run)


@app.route("/api/chat/requests/<int:request_id>/<action>", methods=["POST"])
@student_api
def api_chat_request_answer(request_id, action):
    blocked = _write_guard()
    if blocked:
        return blocked
    if action not in ("accept", "reject"):
        return fail("bad_request", "Unknown action.", 400)
    return _wrap(lambda: ok({"conversation_id": chat.answer_request(session["student_id"], request_id, action == "accept")}))


def _int(name, default=0):
    try:
        return max(0, int(request.args.get(name) or default))
    except (TypeError, ValueError):
        return default


@app.route("/api/chat/c/<int:cid>/messages", methods=["GET", "POST"])
@student_api
def api_chat_messages(cid):
    me = session["student_id"]
    if request.method == "GET":
        return _wrap(lambda: ok(chat.history(me, cid, _int("before") or None, _readonly())))
    blocked = _write_guard()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}

    def run():
        msg, created = chat.send_text(me, cid, str(data.get("uuid", "")), str(data.get("body", "")),
                                      _reply_id(data.get("reply_to")))
        return ok({"message": msg, "created": created}, status=201 if created else 200)
    return _wrap(run)


def _reply_id(raw):
    if raw in (None, "", 0):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise chat.ChatError("bad_reply", "You can't reply to that message.", 400)


@app.route("/api/chat/c/<int:cid>/attachments", methods=["POST"])
@student_api
def api_chat_attachment(cid):
    """Multipart: file, uuid, optional body (caption) and reply_to. Pictures -> Cloudinary, documents -> private folder."""
    blocked = _write_guard()
    if blocked:
        return blocked
    me = session["student_id"]
    f = request.files.get("file")
    if f is None or not f.filename:
        return fail("empty", "Please choose a file first.", 400)
    data = f.read(MAX_UPLOAD_BYTES + 1)

    def run():
        if len(data) > MAX_UPLOAD_BYTES:
            raise chat.ChatError("too_large", "The file is larger than 10 MB.", 413)
        msg, created = chat.send_attachment(me, cid, request.form.get("uuid", ""), f.filename, data,
                                            request.form.get("body", ""), _reply_id(request.form.get("reply_to")))
        return ok({"message": msg, "created": created}, status=201 if created else 200)
    return _wrap(run)


@app.route("/api/chat/messages/<int:message_id>/edit", methods=["POST"])
@student_api
def api_chat_edit(message_id):
    blocked = _write_guard()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}
    return _wrap(lambda: ok({"message": chat.edit_message(session["student_id"], message_id, str(data.get("body", "")))}))


@app.route("/api/chat/messages/<int:message_id>/history")
@student_api
def api_chat_edit_history(message_id):
    return _wrap(lambda: ok({"versions": chat.edit_history(session["student_id"], message_id)}))


@app.route("/api/chat/messages/<int:message_id>/hide", methods=["POST"])
@student_api
def api_chat_hide(message_id):
    """Delete for me: only this student stops seeing the message."""
    blocked = _write_guard()
    if blocked:
        return blocked

    def run():
        chat.hide_for_me(session["student_id"], message_id)
        return ok({"id": message_id})
    return _wrap(run)


@app.route("/api/chat/messages/<int:message_id>/file")
@student_api
def api_chat_file(message_id):
    """A shared document. Only the two people in the chat can download it; always as a download, never in the page."""
    try:
        path, name, mime = chat.file_for_download(session["student_id"], message_id)
    except chat.ChatError as exc:
        return fail(exc.code, exc.message, exc.status)
    if not os.path.isfile(path):
        return fail("not_found", "File not found.", 404)
    resp = send_file(path, mimetype=mime, as_attachment=True, download_name=name, conditional=False)
    resp.headers["Cache-Control"] = "private, no-store"
    resp.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return resp


@app.route("/api/chat/c/<int:cid>/poll")
@student_api
def api_chat_poll(cid):
    return _wrap(lambda: ok(chat.poll(session["student_id"], cid, _int("after"), request.args.get("since"), _readonly())))


@app.route("/api/chat/c/<int:cid>/seen", methods=["POST"])
@student_api
def api_chat_seen(cid):
    if _readonly():
        return ok({"updated": 0})
    data = request.get_json(silent=True) or {}
    try:
        upto = int(data.get("upto") or 0) or None
    except (TypeError, ValueError):
        upto = None
    return _wrap(lambda: ok({"updated": chat.mark_seen(session["student_id"], cid, upto)}))


@app.route("/api/chat/status-token")
@student_api
def api_chat_status_token():
    """Short-lived signed token + the PUBLIC settings for the separate Chat Status Engine.

    Works for a teacher "viewing as" a student too, but the token is then marked read-only, so the engine refuses every
    write (heartbeat, receipts) for it. If the engine is off the answer is simply {"enabled": false}.
    """
    cfg = chat_status_token.public_config()
    if not cfg.get("enabled"):
        return ok({"enabled": False})
    try:
        token, ttl = chat_status_token.status_token(session["student_id"], _readonly())
    except Exception:
        app.logger.exception("chat status token failed")
        return ok({"enabled": False})
    body, status = ok(dict(cfg, token=token, expires_in=ttl, readonly=_readonly()))
    body.headers["Cache-Control"] = "no-store"          # a token must never be cached by the browser or a proxy
    return body, status


@app.route("/api/chat/c/<int:cid>/receipt-events", methods=["POST"])
@student_api
def api_chat_receipt_events(cid):
    """Signed (sent | delivered | seen) events for messages whose state is already stored in SQLite."""
    blocked = _write_guard()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}
    action = str(data.get("action", ""))
    ids = data.get("ids") if isinstance(data.get("ids"), list) else []
    return _wrap(lambda: ok({"events": chat.receipt_events(session["student_id"], cid, action, ids)}))


@app.route("/api/chat/c/<int:cid>/typing", methods=["POST"])
@student_api
def api_chat_typing(cid):
    if _readonly():
        return ok({})
    data = request.get_json(silent=True) or {}

    def run():
        chat.set_typing(session["student_id"], cid, bool(data.get("typing")))
        return ok({})
    return _wrap(run)


@app.route("/api/chat/messages/<int:message_id>/delete", methods=["POST"])
@student_api
def api_chat_delete(message_id):
    blocked = _write_guard()
    if blocked:
        return blocked

    def run():
        chat.delete_for_everyone(session["student_id"], message_id)
        return ok({"id": message_id})
    return _wrap(run)

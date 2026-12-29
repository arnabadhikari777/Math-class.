# -*- coding: utf-8 -*-
"""Student AI assistant API (prefix /api/v1/ai).

Identity ALWAYS comes from the Unpredictable Class session. The browser sends only the
message text, an optional conversation id and an optional test id; the test id
is checked against the database and never trusted for results or answers.
"""
import re
import time
from datetime import datetime

from flask import Blueprint, request, session

from backend.ai import context, provider
from backend.ai import exam_guard
from backend.db import get_db
from backend.services import settings_service
from backend.db.connection import escape_like
from backend.middleware.rate_limit import _bucket_ok
from backend.utils.api_response import fail, ok, page_meta, paging, student_api
from backend.services import doubt_service as ds
from backend.ai import names
from backend.services import student_service as svc
from backend.utils.timeutil import now_ist

bp = Blueprint("api_ai", __name__, url_prefix="/api/v1/ai")

MAX_MESSAGE_CHARS = 2000
MAX_BODY_BYTES = 20000
MAX_MESSAGES_PER_CONVERSATION = 200
MAX_TITLE_CHARS = 80


def _now():
    return now_ist().isoformat(sep=" ", timespec="seconds")


def _limit_ok(bucket, limit, window):
    """Same limiter as the rest of the site (backend/middleware/rate_limit.py)."""
    return _bucket_ok(bucket, limit, window)


def _int_env(name, default):
    import os
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _answered_by(provider_name):
    """Student-facing alias only (never the real provider name)."""
    cid, label = provider.alias_of(provider_name)
    return {"id": cid, "label": label} if cid else None


def _msg(row):
    out = {"id": row["id"], "role": row["role"], "content": row["content"],
           "created_at": row["created_at"]}
    if row["role"] == "assistant":
        out["answered_by"] = _answered_by(row["provider"])
    return out


def _persona_prompt(base, provider_name):
    _cid, label = provider.alias_of(provider_name)
    if not label:
        return base
    return (base + f"\n\nYour name here is {label}. If asked who or what you are, say you are {label}, "
            "the class AI assistant. Do not name any AI company, model or provider.")


def _own_conversation(conn, cid, sid):
    """None unless the conversation exists, belongs to this student and was not deleted by them."""
    return conn.execute("SELECT * FROM ai_conversations WHERE id=? AND student_id=? AND deleted_at IS NULL",
                        (cid, sid)).fetchone()


@bp.get("/status")
@student_api
def status():
    with get_db() as conn:
        locked = context.active_test(conn, session["student_id"])
    with get_db() as conn:
        prefs = settings_service.get(conn, session["student_id"])
    return ok({"enabled": provider.is_enabled(),
               "choices": provider.student_choices(),
               "default_choice": prefs["ai_default_choice"],
               "test_mode": bool(locked) or False,
               "viewing_as_teacher": bool(session.get("impersonating"))})


@bp.get("/conversations")
@student_api
def conversations():
    """The student's own chats, newest first. ``?q=`` searches titles AND message text (own chats only)."""
    page, per_page, offset = paging(20, 50)
    sid = session["student_id"]
    q = " ".join(request.args.get("q", "").split())[:80]
    where, params = "student_id=? AND deleted_at IS NULL", [sid]
    if q:
        like = "%" + escape_like(q) + "%"
        where += (" AND (title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM ai_messages m "
                  "WHERE m.conversation_id=ai_conversations.id AND m.content LIKE ? ESCAPE '\\'))")
        params += [like, like]
    with get_db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM ai_conversations WHERE " + where, params).fetchone()[0]
        rows = conn.execute(
            "SELECT id, title, test_id, doubt_id, created_at, updated_at FROM ai_conversations WHERE " + where +
            " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?", params + [per_page, offset]).fetchall()
    return ok([dict(r) for r in rows], page_meta(page, per_page, total))


def _clean_title(raw):
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(raw or ""))
    return " ".join(text.split())[:MAX_TITLE_CHARS]


@bp.post("/conversations/<int:cid>/rename")
@student_api
def rename_conversation(cid):
    sid = session["student_id"]
    if session.get("impersonating"):
        return fail("forbidden", "Not available while viewing as a student.", 403)
    body = request.get_json(silent=True)
    title = _clean_title(body.get("title") if isinstance(body, dict) else "")
    if not title:
        return fail("invalid_param", "Please type a name for the chat.")
    if not _limit_ok(f"airen:{sid}", 60, 3600):
        return fail("rate_limited", "Too many changes. Please wait a little.", 429)
    with get_db() as conn:
        if _own_conversation(conn, cid, sid) is None:
            return fail("not_found", "Conversation not found.", 404)
        conn.execute("UPDATE ai_conversations SET title=? WHERE id=? AND student_id=?", (title, cid, sid))
        conn.commit()
    return ok({"id": cid, "title": title})


@bp.post("/conversations/<int:cid>/delete")
@bp.delete("/conversations/<int:cid>")
@student_api
def delete_conversation(cid):
    """Hides the chat from the student (soft delete): the rows stay, the AI no longer recalls it."""
    sid = session["student_id"]
    if session.get("impersonating"):
        return fail("forbidden", "Not available while viewing as a student.", 403)
    if not _limit_ok(f"aidel:{sid}", 60, 3600):
        return fail("rate_limited", "Too many changes. Please wait a little.", 429)
    with get_db() as conn:
        conv = _own_conversation(conn, cid, sid)
        if conv is None:
            return fail("not_found", "Conversation not found.", 404)
        if conv["doubt_id"]:
            return fail("belongs_to_doubt", "This chat belongs to a saved doubt. Delete the doubt to remove it.", 409)
        conn.execute("UPDATE ai_conversations SET deleted_at=? WHERE id=? AND student_id=?", (_now(), cid, sid))
        conn.commit()
    return ok({"id": cid, "deleted": True})


@bp.get("/conversations/<int:cid>/messages")
@student_api
def messages(cid):
    sid = session["student_id"]
    with get_db() as conn:
        if _own_conversation(conn, cid, sid) is None:
            return fail("not_found", "Conversation not found.", 404)
        rows = conn.execute(
            "SELECT id, role, content, provider, created_at FROM ai_messages WHERE conversation_id=? "
            "ORDER BY id ASC LIMIT ?", (cid, MAX_MESSAGES_PER_CONVERSATION)).fetchall()
    return ok([_msg(r) for r in rows])


@bp.post("/chat")
@student_api
def chat():
    sid = session["student_id"]
    if session.get("impersonating"):
        # a teacher 'viewing as' a student must not write chats under the student's name
        return fail("forbidden", "AI chat is not available while viewing as a student.", 403)
    if (request.content_length or 0) > MAX_BODY_BYTES:
        return fail("too_large", "Message is too large.", 413)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return fail("invalid_param", "Send JSON.")
    text = body.get("message")
    if not isinstance(text, str) or not text.strip():
        return fail("invalid_param", "Message cannot be empty.")
    text = text.strip()
    if len(text) > MAX_MESSAGE_CHARS:
        return fail("invalid_param", f"Message is too long (max {MAX_MESSAGE_CHARS} characters).")
    cid = body.get("conversation_id")
    if cid is not None and (not isinstance(cid, int) or isinstance(cid, bool)):
        return fail("invalid_param", "conversation_id must be a number.")
    prefer = body.get("ai")
    if prefer is not None:
        if not isinstance(prefer, str) or prefer not in {c["id"] for c in provider.student_choices()}:
            return fail("invalid_param", "That AI is not available.")
    hint_test = body.get("test_id")
    if hint_test is not None and (not isinstance(hint_test, int) or isinstance(hint_test, bool)):
        return fail("invalid_param", "test_id must be a number.")
    doubt_id = body.get("doubt_id")
    if doubt_id is not None and (not isinstance(doubt_id, int) or isinstance(doubt_id, bool)):
        return fail("invalid_param", "doubt_id must be a number.")

    if not provider.is_enabled():
        return fail("ai_not_configured", "AI assistant is not available right now.", 503)
    if not (_limit_ok(f"ai10:{sid}", _int_env("AI_RATE_PER_10MIN", 20), 600)
            and _limit_ok(f"aiday:{sid}", _int_env("AI_RATE_PER_DAY", 150), 86400)):
        return fail("rate_limited", "You are sending messages too fast. Please wait a little.", 429)

    # ---- read phase (connection closed before the slow provider call) ----
    with get_db() as conn:
        student = svc.get_student(conn, sid)
        if student is None or student["is_blocked"]:
            return fail("forbidden", "Account not available.", 403)
        prefs = settings_service.get(conn, sid)
        if prefer is None and prefs["ai_default_choice"] in {c["id"] for c in provider.student_choices()}:
            prefer = prefs["ai_default_choice"]            # the student's saved default AI (a normal choice, not forced)
        conv = None
        doubt = None
        # ---- which saved doubt (if any) is this message about?  Always the student's OWN doubts. ----
        if doubt_id is not None:                                   # 1. explicit selection
            doubt = ds.get_own(conn, doubt_id, sid)
            if doubt is None:
                return fail("not_found", "Doubt not found.", 404)
        elif cid is not None:                                      # 2. conversation already belongs to a doubt
            r = conn.execute("SELECT doubt_id FROM ai_conversations WHERE id=? AND student_id=?", (cid, sid)).fetchone()
            if r and r["doubt_id"]:
                doubt = ds.get_own(conn, r["doubt_id"], sid)
        elif ds.looks_like_doubt_reference(text):                  # 3-6. search the student's own doubts
            res = ds.resolve(conn, sid, text)
            if res["status"] == "resolved":
                doubt = res["doubt"]
            elif res["status"] == "ambiguous":
                return ok({"needs_choice": True, "candidates": res["candidates"], "reason": "several"})
            else:
                cands = ds.picker_list(conn, sid, 6)
                if cands:      # unclear reference: never guess, let the student choose
                    return ok({"needs_choice": True, "candidates": cands, "reason": "unclear"})
        if doubt is not None:
            # a doubt always uses ITS OWN conversation; a different conversation id is ignored (no mixing)
            cid = ds.conversation_for(conn, doubt, _now())
            conn.commit()
        if cid is not None:
            conv = _own_conversation(conn, cid, sid)
            if conv is None:
                return fail("not_found", "Conversation not found.", 404)
            n = conn.execute("SELECT COUNT(*) FROM ai_messages WHERE conversation_id=?", (cid,)).fetchone()[0]
            if n >= MAX_MESSAGES_PER_CONVERSATION:
                return fail("conversation_full", "This chat is full. Please start a new chat.", 409)
        test_ref = None
        if conv is None and hint_test is not None:
            t = conn.execute("SELECT id, class_name FROM tests WHERE id=?", (hint_test,)).fetchone()
            from backend.middleware.guards import _visible
            if t is not None and _visible(t["class_name"], student["class_name"]):
                test_ref = t["id"]  # reference only; correctness data still comes from results
        locked = context.active_test(conn, sid)
        system = context.build_system_prompt(conn, student, locked, query=text, conversation_id=cid,
                                            include_doubts=doubt is None, prefs=prefs,
                                             memory=not session.get("impersonating"))
        if doubt is not None:
            system += ds.prompt_block(doubt)
        history = []
        if conv is not None:
            # history is read from OUR database, never from a provider: every AI sees the same conversation
            history, digest = context.conversation_history(conn, cid)
            if digest:
                system += "\n\n" + digest
        open_qs, test_question = [], False
        if locked:  # open test: practice examples only, no history/records/doubts, numbers hidden
            system = exam_guard.build_prompt(context._clean_name(student["name"]), student["class_name"], prefs)
            history = []
            open_qs = exam_guard.open_questions(conn, locked["id"], locked.get("attempt_id"))
            test_question = any(exam_guard.matches_question(text, q) for q in open_qs)
    turns = history + [{"role": "user", "text": exam_guard.hide_numbers(text) if locked else text}]

    try:
        student_name = context._clean_name(student["name"])
        sent = [dict(t) for t in turns]        # filled per provider, because each has its own AI name

        def prompt_for(provider_name):
            label = provider.alias_of(provider_name)[1] or ""
            for target, original in zip(sent, turns):
                target["text"] = names.mask(original["text"], student_name, label)
            return names.mask(_persona_prompt(system, provider_name), student_name, label) + "\n\n" + names.RULE

        answer, used = provider.ask(prompt_for, sent, prefer=prefer)
        answer = names.restore(answer, student_name, provider.alias_of(used)[1] or "")
        if locked:
            # last line of defence: the reply is checked against the real questions of the running test
            if exam_guard.reply_leaks(answer, open_qs):
                try:
                    answer, used = provider.ask(
                        lambda pn: prompt_for(pn) + "\n\n" + exam_guard.RETRY_RULE, sent, prefer=prefer)
                    answer = names.restore(answer, student_name, provider.alias_of(used)[1] or "")
                except provider.AIError:
                    answer = exam_guard.SAFE_REPLY
                if exam_guard.reply_leaks(answer, open_qs):
                    answer = exam_guard.SAFE_REPLY
            elif test_question:
                answer = exam_guard.NOTICE + "\n\n" + answer
    except provider.AIError as exc:
        return fail(exc.code, exc.message, exc.status)

    # ---- write phase: both messages saved together, only after a real answer ----
    now = _now()
    with get_db() as conn:
        if conv is None:
            cur = conn.execute(
                "INSERT INTO ai_conversations (student_id, title, test_id, created_at, updated_at) "
                "VALUES (?,?,?,?,?)", (sid, " ".join(text.split())[:60], test_ref, now, now))
            cid = cur.lastrowid
        else:
            conn.execute("UPDATE ai_conversations SET updated_at=? WHERE id=?", (now, cid))
        conn.execute("INSERT INTO ai_messages (conversation_id, role, content, created_at) VALUES (?,?,?,?)",
                     (cid, "user", text, now))
        cur = conn.execute(
            "INSERT INTO ai_messages (conversation_id, role, content, provider, created_at) VALUES (?,?,?,?,?)",
            (cid, "assistant", answer, used, now))
        reply_id = cur.lastrowid
        if doubt is not None:      # AI activity only touches the AI columns, never the teacher's
            ds.update_summary(conn, doubt, answer)
        conn.commit()
    by = _answered_by(used)
    return ok({"conversation_id": cid,
               "doubt": ({"id": doubt["id"], "subject": doubt["subject"]} if doubt is not None else None),
               "test_mode": bool(locked) or False,
               "fallback": bool(prefer and by and by["id"] != prefer),
               "message": {"id": reply_id, "role": "assistant", "content": answer, "created_at": now,
                           "answered_by": by}})


# ---------------------------------------------------------------- saved doubts inside the AI chat
@bp.get("/doubts")
@student_api
def my_doubts():
    """The student's OWN doubts, for the picker inside the AI chat (short previews only)."""
    with get_db() as conn:
        return ok(ds.picker_list(conn, session["student_id"], 20))


@bp.get("/doubts/<int:did>/messages")
@student_api
def doubt_messages(did):
    """Per-doubt AI history. 404 for a doubt that is not this student's."""
    sid = session["student_id"]
    with get_db() as conn:
        d = ds.get_own(conn, did, sid)
        if d is None:
            return fail("not_found", "Doubt not found.", 404)
        cid, rows = ds.ai_messages(conn, did, MAX_MESSAGES_PER_CONVERSATION)
    return ok({"conversation_id": cid, "doubt": {"id": d["id"], "subject": d["subject"]},
               "messages": [_msg(r) for r in rows]})

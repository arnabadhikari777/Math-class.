# -*- coding: utf-8 -*-
"""Student-to-student chat: privacy, people, requests, messages, delivered/seen, online/last-seen, typing.

Plain sqlite3 like the rest of the project. Every function takes the CURRENT student's id as ``me``
and re-checks on the server that ``me`` belongs to the conversation: hiding a button is never the lock.

Message status (like WhatsApp):   sent  ->  delivered (the other student's app got it)  ->  seen (they opened it)
Presence:  "online" = the student's browser touched the site in the last ONLINE_SECONDS seconds.
Privacy:   PUBLIC (default) = anybody may start a chat.  PRIVATE = others must send a request first.
Notifications: go through the existing Unpredictable Class notification system (bell + phone push) and never
               contain the text of a message.
"""
import logging
import re
import sqlite3
import time
from datetime import datetime, timezone

from werkzeug.utils import secure_filename

from backend import config
from backend.db.connection import escape_like, get_db
from backend.middleware.rate_limit import _bucket_ok
from backend.services import chat_clear, chat_files, chat_status_token, image_service, image_store, settings_service
from backend.services.notification_service import mark_link_read, notify_student

log = logging.getLogger(__name__)

ONLINE_SECONDS = 45          # heartbeat is ~20 s, so 45 s tolerates one missed beat
TYPING_SECONDS = 6
ACTIVE_SECONDS = 12          # "has this conversation open right now" (no push needed then)
MAX_BODY = 2000
PAGE = 40
PEOPLE_PER_PAGE = 20
# The teacher chats through ONE reserved students row, so the same tables, receipts and attachments are used.
# TEACHER_KEY sits in its email column and is not a valid address: registration, login and reset can never reach it.
TEACHER_KEY = "system:teacher-chat"
_UUID_RE = re.compile(r"^[A-Za-z0-9\-]{8,36}$")
_ELIGIBLE = "s.is_verified=1 AND s.is_blocked=0 AND COALESCE(s.is_archived,0)=0"


class ChatError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


# ------------------------------------------------------------------ time helpers
def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def now():
    """UTC, fixed format, so string comparison == time comparison."""
    return _utcnow().strftime("%Y-%m-%dT%H:%M:%S.%f")


def iso_z(value):
    return (value + "Z") if value else None


def _age_seconds(value):
    try:
        return (_utcnow() - datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f")).total_seconds()
    except (TypeError, ValueError):
        return None


def is_online(last_seen):
    age = _age_seconds(last_seen)
    return age is not None and age <= ONLINE_SECONDS


# ------------------------------------------------------------------ profile / privacy / presence
def _upsert(conn, sid, **cols):
    keys = list(cols)
    conn.execute(
        "INSERT INTO chat_profiles (student_id, %s) VALUES (?, %s) ON CONFLICT(student_id) DO UPDATE SET %s"
        % (", ".join(keys), ", ".join("?" * len(keys)), ", ".join("%s=excluded.%s" % (k, k) for k in keys)),
        [sid] + [cols[k] for k in keys])


def touch(me):
    """Heartbeat: mark the student as online right now."""
    with get_db() as conn:
        _upsert(conn, me, last_seen_at=now())
        conn.commit()


def get_privacy(me):
    with get_db() as conn:
        row = conn.execute("SELECT is_public FROM chat_profiles WHERE student_id=?", (me,)).fetchone()
    return True if row is None else bool(row["is_public"])


def set_privacy(me, is_public):
    with get_db() as conn:
        _upsert(conn, me, is_public=1 if is_public else 0)
        conn.commit()


def teacher_row_id(conn):
    """Id of the reserved row the teacher chats as (None until teacher chat is first used)."""
    row = conn.execute("SELECT id FROM students WHERE email=?", (TEACHER_KEY,)).fetchone()
    return row["id"] if row else None


def _student(conn, sid):
    """A chat participant: an eligible student, or the teacher."""
    return conn.execute(
        "SELECT s.id, s.name, s.class_name, s.profile_image_url, COALESCE(p.is_public,1) AS is_public, p.last_seen_at, "
        "(s.email=?) AS verified, t.name_font "       # verified = the reserved teacher row, nothing else
        "FROM students s LEFT JOIN chat_profiles p ON p.student_id=s.id "
        "LEFT JOIN teacher_chat_identity t ON t.student_id=s.id "
        "WHERE s.id=? AND ((" + _ELIGIBLE + ") OR s.email=?)", (TEACHER_KEY, sid, TEACHER_KEY)).fetchone()


def _peer_card(row, privacy=None):
    """``privacy`` = the PEER's own settings; the photo is only added when they allow it."""
    card = {"id": row["id"], "name": row["name"], "class_name": row["class_name"],
            "is_public": bool(row["is_public"])}
    if privacy is not None and privacy.get("chat_show_photo", True) and "profile_image_url" in row.keys() \
            and row["profile_image_url"]:
        card["avatar"] = image_store.thumb(row["profile_image_url"], 96)
    if "verified" in row.keys() and row["verified"]:
        card["verified"] = True
        card["name_font"] = row["name_font"] or "classic"
    else:                     # a student's name can never carry a hand-made check mark
        card["name"] = teacher_identity.strip_badge_chars(card["name"])
    return card


# ------------------------------------------------------------------ conversations
def _pair(a, b):
    return (a, b) if a < b else (b, a)


def _find(conn, a, b):
    low, high = _pair(a, b)
    return conn.execute("SELECT * FROM chat_conversations WHERE user_low=? AND user_high=?", (low, high)).fetchone()


def _get_or_create(conn, a, b):
    row = _find(conn, a, b)
    if row:
        return row["id"]
    low, high = _pair(a, b)
    stamp = now()
    try:
        cur = conn.execute("INSERT INTO chat_conversations (user_low, user_high, last_message_at, created_at) "
                           "VALUES (?,?,?,?)", (low, high, stamp, stamp))
        return cur.lastrowid
    except sqlite3.IntegrityError:           # two taps at once: the other one won, use its row
        return _find(conn, a, b)["id"]


def _member(conn, me, cid):
    row = conn.execute("SELECT * FROM chat_conversations WHERE id=?", (cid,)).fetchone()
    if row is None or me not in (row["user_low"], row["user_high"]):
        raise ChatError("not_found", "Conversation not found.", 404)
    return row


def _other(conv, me):
    return conv["user_high"] if me == conv["user_low"] else conv["user_low"]


def can_open(me, cid):
    with get_db() as conn:
        try:
            _member(conn, me, cid)
            return True
        except ChatError:
            return False


def start(me, other_id):
    """Open (or create) the chat with another student. Private accounts need a request first."""
    if me == other_id:
        raise ChatError("self", "You cannot chat with yourself.")
    with get_db() as conn:
        other = _student(conn, other_id)
        if other is None or other_id == teacher_row_id(conn):     # only the teacher opens a teacher chat
            raise ChatError("not_found", "Student not found.", 404)
        existing = _find(conn, me, other_id)
        if existing:
            return existing["id"]
        if not other["is_public"]:
            raise ChatError("needs_request", "This account is private. Send a chat request first.", 403)
        cid = _get_or_create(conn, me, other_id)
        conn.commit()
        return cid


# ------------------------------------------------------------------ requests (private accounts)
def _pending(conn, sender, receiver):
    return conn.execute("SELECT * FROM chat_requests WHERE sender_id=? AND receiver_id=? AND status='pending'",
                        (sender, receiver)).fetchone()


def send_request(me, other_id):
    if me == other_id:
        raise ChatError("self", "You cannot send a request to yourself.")
    with get_db() as conn:
        other, mine = _student(conn, other_id), _student(conn, me)
        if other is None or mine is None or other_id == teacher_row_id(conn):
            raise ChatError("not_found", "Student not found.", 404)
        if _find(conn, me, other_id):
            raise ChatError("already_chatting", "You can already chat with this student.")
        if other["is_public"]:
            raise ChatError("use_message", "This account is public: just open the chat.")
        if _pending(conn, other_id, me):
            raise ChatError("they_sent", "This student already sent you a request. Accept it in Requests.")
        if _pending(conn, me, other_id):
            raise ChatError("already_pending", "Your request is already waiting.")
        try:
            conn.execute("INSERT INTO chat_requests (sender_id, receiver_id, created_at) VALUES (?,?,?)",
                         (me, other_id, now()))
        except sqlite3.IntegrityError:
            raise ChatError("already_pending", "Your request is already waiting.")
        conn.commit()
        sender_name = mine["name"]
    notify_student(other_id, "Chat request", "%s wants to chat with you." % sender_name, "/chat?tab=requests")


def answer_request(me, request_id, accept):
    """Only the receiver can answer, and only once (the UPDATE is atomic)."""
    with get_db() as conn:
        req = conn.execute("SELECT * FROM chat_requests WHERE id=? AND receiver_id=?", (request_id, me)).fetchone()
        if req is None:
            raise ChatError("not_found", "Request not found.", 404)
        changed = conn.execute(
            "UPDATE chat_requests SET status=?, responded_at=? WHERE id=? AND receiver_id=? AND status='pending'",
            ("accepted" if accept else "rejected", now(), request_id, me)).rowcount
        if not changed:
            raise ChatError("not_pending", "This request was already answered.")
        me_row = _student(conn, me)
        cid = _get_or_create(conn, req["sender_id"], me) if accept else None
        conn.commit()
        my_name = me_row["name"] if me_row else "A student"
    if accept:
        notify_student(req["sender_id"], "Request accepted", "%s accepted your chat request." % my_name, "/chat/%d" % cid)
    return cid


def incoming_requests(me):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT r.id, r.created_at, s.id AS sid, s.name, s.class_name FROM chat_requests r "
            "JOIN students s ON s.id=r.sender_id WHERE r.receiver_id=? AND r.status='pending' "
            "AND s.is_blocked=0 AND COALESCE(s.is_archived,0)=0 ORDER BY r.id DESC", (me,)).fetchall()
    return [{"id": r["id"], "student_id": r["sid"], "name": r["name"], "class_name": r["class_name"],
             "created_at": iso_z(r["created_at"])} for r in rows]


# ------------------------------------------------------------------ people
def list_people(me, q="", page=1):
    term = (q or "").strip()[:40]
    page = max(1, int(page or 1))
    sql = ("SELECT s.id, s.name, s.class_name, COALESCE(p.is_public,1) AS is_public FROM students s "
           "LEFT JOIN chat_profiles p ON p.student_id=s.id WHERE s.id!=? AND " + _ELIGIBLE)
    args = [me]
    if term:
        sql += " AND s.name LIKE ? ESCAPE '\\'"
        args.append("%" + escape_like(term) + "%")
    sql += " ORDER BY lower(s.name), s.id LIMIT ? OFFSET ?"
    args += [PEOPLE_PER_PAGE + 1, (page - 1) * PEOPLE_PER_PAGE]
    with get_db() as conn:
        rows = conn.execute(sql, args).fetchall()
        has_next = len(rows) > PEOPLE_PER_PAGE
        rows = rows[:PEOPLE_PER_PAGE]
        out = []
        for r in rows:
            card = _peer_card(r)
            conv = _find(conn, me, r["id"])
            card["conversation_id"] = conv["id"] if conv else None
            card["request_sent"] = bool(_pending(conn, me, r["id"]))
            card["request_received"] = bool(_pending(conn, r["id"], me))
            out.append(card)
    return out, has_next


# ------------------------------------------------------------------ messages
MAX_CHAT_IMAGE_BYTES = config.CHAT_MAX_IMAGE_SIZE_MB * 1024 * 1024
MAX_EDITS = 30
# Not visible to a student = "delete for me" OR cleared with Clear Chat. ONE ``?`` = the student id.
_NOT_HIDDEN = ("NOT EXISTS (SELECT 1 FROM (SELECT ? AS sid) v WHERE EXISTS (SELECT 1 FROM chat_message_hidden h "
               "WHERE h.message_id=chat_messages.id AND h.student_id=v.sid) OR "
               + chat_clear.cleared_sql("chat_messages", "v.sid") + ")")


def _visible_row(conn, me, message_id):
    """The message, only if this student can still see it (cleared messages can't be edited/deleted any more)."""
    return conn.execute("SELECT * FROM chat_messages WHERE id=? AND " + _NOT_HIDDEN, (message_id, me)).fetchone()


def _preview_text(p):
    if p is None or p["deleted_for_all"]:
        return ""
    if p["kind"] == "image":
        return "Photo"
    if p["kind"] == "video":
        return "Video"
    if p["kind"] == "file":
        return p["attachment_name"] or "File"
    return (p["body"] or "")[:120]


def _attachment(row, api="/api/chat"):
    if row["deleted_for_all"] or row["kind"] not in ("image", "video", "file"):
        return None
    if row["kind"] == "image":
        return {"kind": "image", "url": image_store.thumb(row["attachment_url"], 720), "full": row["attachment_url"],
                "name": row["attachment_name"], "size": row["attachment_size"]}
    if row["kind"] == "video":
        return {"kind": "video", "url": "%s/messages/%d/video" % (api, row["id"]), "name": row["attachment_name"],
                "size": row["attachment_size"], "mime": row["attachment_mime"]}
    return {"kind": "file", "url": "%s/messages/%d/file" % (api, row["id"]), "name": row["attachment_name"],
            "size": row["attachment_size"], "mime": row["attachment_mime"]}


def _reply_thumb(p):
    """Small picture for a quoted photo (None for everything else) so a reply to an image shows what it is about."""
    if p is None or p["deleted_for_all"] or p["kind"] != "image" or not p["attachment_url"]:
        return None
    return image_store.thumb(p["attachment_url"], 120)


def _serialize(row, me, reply_row=None, api="/api/chat"):
    deleted = bool(row["deleted_for_all"])
    reply = None
    if row["reply_to_id"]:
        reply = {"id": row["reply_to_id"], "mine": bool(reply_row and reply_row["sender_id"] == me),
                 "kind": reply_row["kind"] if reply_row else "text",
                 "text": _preview_text(reply_row), "deleted": reply_row is None or bool(reply_row["deleted_for_all"]),
                 "thumb": _reply_thumb(reply_row), "gone": reply_row is None}
    return {
        "id": row["id"], "mine": row["sender_id"] == me, "kind": row["kind"],
        "body": "" if deleted else row["body"], "deleted": deleted,
        "edited": bool(row["edited_at"]) and not deleted,
        "reply": None if deleted else reply, "attachment": _attachment(row, api),
        "status": row["status"], "created_at": iso_z(row["created_at"]),
        "delivered_at": iso_z(row["delivered_at"]), "seen_at": iso_z(row["seen_at"]),
    }


def _serialize_many(conn, rows, me):
    ids = list({r["reply_to_id"] for r in rows if r["reply_to_id"]})
    prev = {}
    if ids:
        marks = ",".join("?" * len(ids))
        for p in conn.execute("SELECT id, sender_id, body, kind, attachment_name, attachment_url, deleted_for_all FROM chat_messages "
                              "WHERE id IN (%%s) AND NOT %s" % chat_clear.cleared_sql("chat_messages", "?")
                              % marks, ids + [me]):
            prev[p["id"]] = p
    api = "/api/teacher-chat" if me == teacher_row_id(conn) else "/api/chat"
    out = [_serialize(r, me, prev.get(r["reply_to_id"]), api) for r in rows]
    if out:       # both participants must be able to see which messages an AI wrote
        marks = ",".join("?" * len(out))
        try:
            auto = {a[0] for a in conn.execute("SELECT message_id FROM ai_auto_messages WHERE message_id IN (%s)"
                                               % marks, [m["id"] for m in out])}
        except sqlite3.OperationalError:          # migration 031 not applied yet
            auto = set()
        for m in out:
            m["ai"] = m["id"] in auto
    return out


def _peer_state(conn, peer_id, cid):
    p = conn.execute("SELECT last_seen_at, typing_conv_id, typing_at FROM chat_profiles WHERE student_id=?",
                     (peer_id,)).fetchone()
    last_seen = p["last_seen_at"] if p else None
    typing = bool(p and p["typing_conv_id"] == cid and (_age_seconds(p["typing_at"]) or 999) <= TYPING_SECONDS)
    show = settings_service.get(conn, peer_id).get("chat_show_last_seen", True)   # the PEER decides what they share
    return {"online": bool(show and is_online(last_seen)), "last_seen": iso_z(last_seen) if show else None,
            "typing": typing, "shared": bool(show)}


def _live_peer(conn, peer_id, cid):
    """Presence for a poll. The teacher's identity rides along so a change shows in an already open chat."""
    state = _peer_state(conn, peer_id, cid)
    row = _student(conn, peer_id)
    if row is not None and row["verified"]:
        state.update(_peer_card(row, {}), avatar=None)
        if row["profile_image_url"]:
            state["avatar"] = image_store.thumb(row["profile_image_url"], 96)
    return state


def _mark_delivered(conn, me, cid=None):
    stamp = now()
    sql = ("UPDATE chat_messages SET status='delivered', delivered_at=?, updated_at=? "
           "WHERE status='sent' AND sender_id!=? AND ")
    if cid is None:
        sql += "conversation_id IN (SELECT id FROM chat_conversations WHERE user_low=? OR user_high=?)"
        conn.execute(sql, (stamp, stamp, me, me, me))
    else:
        conn.execute(sql + "conversation_id=?", (stamp, stamp, me, cid))


def history(me, cid, before=None, readonly=False):
    with get_db() as conn:
        conv = _member(conn, me, cid)
        peer = _student(conn, _other(conv, me))
        if not readonly:
            _mark_delivered(conn, me, cid)
            conn.commit()
        args = [cid, me]
        sql = "SELECT * FROM chat_messages WHERE conversation_id=? AND " + _NOT_HIDDEN
        if before:
            sql += " AND id<?"
            args.append(int(before))
        rows = conn.execute(sql + " ORDER BY id DESC LIMIT ?", args + [PAGE + 1]).fetchall()
        has_more = len(rows) > PAGE
        rows = list(reversed(rows[:PAGE]))
        card = dict(_peer_card(peer, settings_service.get(conn, peer["id"])),
                    **_peer_state(conn, peer["id"], cid)) if peer else None
        hidden_ids = [r[0] for r in conn.execute(
            "SELECT h.message_id FROM chat_message_hidden h JOIN chat_messages m ON m.id=h.message_id "
            "WHERE h.student_id=? AND m.conversation_id=?", (me, cid))]
        return {"messages": _serialize_many(conn, rows, me), "has_more": has_more, "hidden_ids": hidden_ids,
                **chat_clear.state_for(conn, cid, me),
                "server_time": iso_z(now()), "peer": card}


def poll(me, cid, after=0, since=None, readonly=False):
    """New messages after id ``after`` + status/edit/delete changes since ``since`` (server time of the last poll)."""
    stamp = now()
    with get_db() as conn:
        conv = _member(conn, me, cid)
        if not readonly:
            _mark_delivered(conn, me, cid)
            _upsert(conn, me, last_seen_at=stamp, active_conv_id=cid, active_at=stamp)
            conn.commit()
        new = conn.execute("SELECT * FROM chat_messages WHERE conversation_id=? AND id>? AND " + _NOT_HIDDEN +
                           " ORDER BY id LIMIT 100", (cid, int(after or 0), me)).fetchall()
        updates, hidden = [], []
        if since:
            since_db = since.rstrip("Z")
            updates = conn.execute(
                "SELECT * FROM chat_messages WHERE conversation_id=? AND id<=? AND updated_at>? AND " + _NOT_HIDDEN,
                (cid, int(after or 0), since_db, me)).fetchall()
            hidden = [{"id": r["message_id"], "hidden": True} for r in conn.execute(
                "SELECT h.message_id FROM chat_message_hidden h JOIN chat_messages m ON m.id=h.message_id "
                "WHERE h.student_id=? AND m.conversation_id=? AND h.hidden_at>?", (me, cid, since_db))]
        return {**chat_clear.state_for(conn, cid, me), "messages": _serialize_many(conn, new, me), "updates": _serialize_many(conn, updates, me) + hidden,
                "server_time": iso_z(stamp), "peer": _live_peer(conn, _other(conv, me), cid)}


def mark_seen(me, cid, upto=None):
    stamp = now()
    with get_db() as conn:
        _member(conn, me, cid)
        sql = ("UPDATE chat_messages SET status='seen', seen_at=?, delivered_at=COALESCE(delivered_at,?), updated_at=? "
               "WHERE conversation_id=? AND sender_id!=? AND status!='seen'")
        args = [stamp, stamp, stamp, cid, me]
        if upto:
            sql += " AND id<=?"
            args.append(int(upto))
        changed = conn.execute(sql, args).rowcount
        conn.commit()
    mark_link_read(me, "/chat/%d" % cid)
    return changed


def set_typing(me, cid, is_typing):
    with get_db() as conn:
        _member(conn, me, cid)
        if is_typing:
            _upsert(conn, me, typing_conv_id=cid, typing_at=now())
        else:
            _upsert(conn, me, typing_conv_id=None, typing_at=None)
        conn.commit()


def _clean_body(body, required):
    body = (body or "").replace("\r\n", "\n").strip()
    if required and not body:
        raise ChatError("empty", "Write something first.")
    if len(body) > MAX_BODY:
        raise ChatError("too_long", "Message is too long (max %d characters)." % MAX_BODY)
    return body


def _send(me, cid, client_uuid, body, reply_to_id=None, att=None, auto_source=None):
    """Insert one message (text or attachment). Returns (serialized, created). A repeated client_uuid returns the
    first message instead of a duplicate."""
    if not _UUID_RE.match(client_uuid or "") or (auto_source is None and client_uuid.startswith("air-")):
        raise ChatError("bad_request", "Invalid message id.")
    stamp = now()
    with get_db() as conn:
        conv = _member(conn, me, cid)
        peer_id = _other(conv, me)
        peer, mine = _student(conn, peer_id), _student(conn, me)
        if peer is None or mine is None:
            raise ChatError("unavailable", "This student is not available for chat right now.", 403)
        dup = conn.execute("SELECT * FROM chat_messages WHERE sender_id=? AND client_uuid=?", (me, client_uuid)).fetchone()
        if dup:                                           # a retry / double tap: same message, no duplicate row
            return _serialize_many(conn, [dup], me)[0], False
        reply_row = None
        if reply_to_id:
            reply_row = conn.execute(
                "SELECT * FROM chat_messages WHERE id=? AND conversation_id=? AND deleted_for_all=0 AND " + _NOT_HIDDEN,
                (int(reply_to_id), cid, me)).fetchone()
            if reply_row is None:
                raise ChatError("bad_reply", "You can't reply to that message.", 400)
        a = att or {}
        cur = conn.execute(
            "INSERT INTO chat_messages (conversation_id, sender_id, body, client_uuid, created_at, updated_at, kind, "
            "reply_to_id, attachment_url, attachment_public_id, attachment_file, attachment_name, attachment_size, "
            "attachment_mime) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, me, body, client_uuid, stamp, stamp, a.get("kind", "text"), reply_row["id"] if reply_row else None,
             a.get("url"), a.get("public_id"), a.get("file"), a.get("name"), a.get("size"), a.get("mime")))
        conn.execute("UPDATE chat_conversations SET last_message_at=? WHERE id=?", (stamp, cid))
        if auto_source is None:
            _upsert(conn, me, typing_conv_id=None, typing_at=None, last_seen_at=stamp)
        else:       # an automatic reply must not make the student look online; same transaction as the message
            conn.execute("INSERT INTO ai_auto_messages (message_id, student_id, conversation_id, source_message_id, "
                         "created_at) VALUES (?,?,?,?,?)", (cur.lastrowid, me, cid, auto_source, stamp))
        row = conn.execute("SELECT * FROM chat_messages WHERE id=?", (cur.lastrowid,)).fetchone()
        unread = conn.execute("SELECT COUNT(*) FROM chat_messages WHERE conversation_id=? AND sender_id=? "
                              "AND status!='seen' AND deleted_for_all=0", (cid, me)).fetchone()[0]
        pp = conn.execute("SELECT active_conv_id, active_at FROM chat_profiles WHERE student_id=?", (peer_id,)).fetchone()
        out = _serialize_many(conn, [row], me)[0]
        conn.commit()
        looking = bool(pp and pp["active_conv_id"] == cid and (_age_seconds(pp["active_at"]) or 999) <= ACTIVE_SECONDS)
        sender_name = mine["name"]
        to_teacher = peer_id == teacher_row_id(conn)
        replied_to_peer = bool(reply_row and reply_row["sender_id"] == peer_id)
    # ONE bell entry per chat (refreshed, never duplicated) + a phone push when the other student is not looking.
    if a.get("kind") == "image":
        msg = "Sent you a photo."
    elif a.get("kind") == "video":
        msg = "Sent you a video."
    elif a.get("kind") == "file":
        msg = "Sent you a file."
    else:
        msg = "Sent you a message." if unread <= 1 else "Sent you %d new messages." % unread
    title = ("%s replied to your message" if replied_to_peer else "New message from %s") % sender_name
    if auto_source is not None:
        title = "Automatic AI reply for %s" % sender_name
    suppress = looking and config.CHAT_PUSH_SUPPRESS_WHEN_CHAT_ACTIVE
    # Chat push has ONE active sender. Default: the Python sender (this file's notify_student). Only when the operator sets
    # CHAT_PUSH_SENDER=rust is the phone push left to the Vercel engine - never both, so nobody gets two notifications.
    rust_push = chat_status_token.rust_sender_active() and auto_source is None   # no browser to notify from
    t_push = time.monotonic()
    saved = not to_teacher and notify_student(
        peer_id, title, msg, "/chat/%d" % cid, push=(not suppress) and not rust_push, message_id=out["id"])
    # Latency trace, stage 1 ("message saved in PythonAnywhere"): ids and numbers only - never the text, a token or a key.
    # The same message id appears in the browser trace (after_send, enqueue_*) and in the Vercel logs (chat_push_trace).
    log.info("chat_push_trace stage=saved mid=%s cid=%s sender=%s python_push=%s suppressed=%s notify_ms=%d",
             out["id"], cid, "rust" if rust_push else "python", bool((not suppress) and not rust_push), bool(suppress),
             int((time.monotonic() - t_push) * 1000))
    if chat_status_token.enabled() and auto_source is None:
        engine = {"sent": chat_status_token.event_token(me, "sent", out["id"], cid, me, peer_id)}
        if rust_push and saved and not suppress and _wants_push(peer_id):
            engine["notify"] = chat_status_token.event_token(me, "notify", out["id"], cid, me, peer_id, title=title)
        out["engine"] = engine
    return out, True


def _wants_push(student_id):
    """The recipient's own switches (Settings) decide whether any phone push is allowed at all."""
    try:
        with get_db() as conn:
            prefs = settings_service.get(conn, student_id)
        return bool(prefs.get("notif_push", True) and prefs.get("notif_chat", True))
    except Exception:
        return False


def receipt_events(me, cid, action, ids):
    """Signed receipt events for messages whose state THIS backend has already stored in SQLite.

    sent      -> only for messages I wrote
    delivered -> only for the other student's messages that are already delivered or seen in SQLite
    seen      -> only for the other student's messages that are already seen in SQLite
    So the engine can never learn a state SQLite does not hold: SQLite stays the single source of truth.
    """
    if action not in ("sent", "delivered", "seen"):
        raise ChatError("bad_request", "Unknown receipt action.", 400)
    clean = []
    for raw in list(ids or [])[:50]:
        try:
            if int(raw) > 0:
                clean.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not clean or not chat_status_token.enabled():
        return []
    with get_db() as conn:
        conv = _member(conn, me, cid)
        peer = _other(conv, me)
        marks = ",".join("?" * len(clean))
        rows = conn.execute("SELECT id, sender_id, status FROM chat_messages WHERE conversation_id=? AND deleted_for_all=0 "
                            "AND id IN (%s)" % marks, [cid] + clean).fetchall()
    out = []
    for r in rows:
        if action == "sent" and r["sender_id"] == me:
            pass
        elif action == "delivered" and r["sender_id"] == peer and r["status"] in ("delivered", "seen"):
            pass
        elif action == "seen" and r["sender_id"] == peer and r["status"] == "seen":
            pass
        else:
            continue
        sender, recipient = (me, peer) if r["sender_id"] == me else (peer, me)
        out.append({"id": r["id"], "token": chat_status_token.event_token(me, action, r["id"], cid, sender, recipient)})
    return out


def send_text(me, cid, client_uuid, body, reply_to_id=None):
    body = _clean_body(body, required=True)
    if not _bucket_ok("chatmsg:%s" % me, 60, 60, fail_open=True):
        raise ChatError("rate_limited", "You are sending too fast. Wait a moment.", 429)
    return _send(me, cid, client_uuid, body, reply_to_id)


def send_attachment(me, cid, client_uuid, filename, data, caption="", reply_to_id=None, stream=None):
    """A picture (-> Cloudinary) or a document (-> private chat folder). Everything is validated first."""
    if not _UUID_RE.match(client_uuid or ""):
        raise ChatError("bad_request", "Invalid message id.")
    caption = _clean_body(caption, required=False)
    if not data and stream is None:
        raise ChatError("empty", "Please choose a file first.")
    if not _bucket_ok("chatatt:%s" % me, 12, 60, fail_open=True):
        raise ChatError("rate_limited", "You are sending files too fast. Wait a moment.", 429)
    with get_db() as conn:
        _member(conn, me, cid)
        dup = conn.execute("SELECT * FROM chat_messages WHERE sender_id=? AND client_uuid=?", (me, client_uuid)).fetchone()
        if dup:                                           # retry of an upload that already worked: no second upload
            return _serialize_many(conn, [dup], me)[0], False
    base = secure_filename(filename or "") or "file"
    uploaded_public, stored_file = None, None
    try:
        kind = None if stream is not None else image_store.detect_type(data[:16])
        if stream is not None:
            try:
                stored_file, size, mime = chat_files.save_video(
                    stream, filename, config.CHAT_MAX_VIDEO_SIZE_MB * 1024 * 1024)
            except chat_files.FileError as exc:
                raise ChatError("bad_file", str(exc), 400)
            att = {"kind": "video", "file": stored_file, "name": base[:120], "size": size, "mime": mime}
        elif kind in ("jpeg", "png", "webp", "gif"):
            try:
                image_store.validate(filename, data, limit=MAX_CHAT_IMAGE_BYTES)
                info = image_store.upload(filename, data, "chat", limit=MAX_CHAT_IMAGE_BYTES)
            except image_store.ImageStoreError as exc:
                raise ChatError("bad_file", str(exc), 400)
            uploaded_public = info["public_id"]
            att = {"kind": "image", "url": info["url"], "public_id": uploaded_public, "name": base[:120],
                   "size": len(data), "mime": "image/" + ("jpeg" if kind == "jpeg" else kind)}
        else:
            try:
                name, ext, mime = chat_files.validate(filename, data)
            except chat_files.FileError as exc:
                raise ChatError("bad_file", str(exc), 400)
            stored_file = chat_files.save(data, ext)
            att = {"kind": "file", "file": stored_file, "name": name[:120], "size": len(data), "mime": mime}
        return _send(me, cid, client_uuid, caption, reply_to_id, att)
    except Exception:
        if uploaded_public:                               # the row was not saved: never leave an orphan behind
            image_service.discard_orphan(uploaded_public, "chat message was not saved")
        if stored_file:
            with get_db() as conn:
                chat_files.discard(conn, stored_file, "chat message was not saved")
                conn.commit()
        raise


def edit_message(me, message_id, body):
    body = _clean_body(body, required=True)
    if not _bucket_ok("chatedit:%s" % me, 30, 60, fail_open=True):
        raise ChatError("rate_limited", "You are editing too fast. Wait a moment.", 429)
    stamp = now()
    with get_db() as conn:
        row = _visible_row(conn, me, message_id)
        if row is None:
            raise ChatError("not_found", "Message not found.", 404)
        _member(conn, me, row["conversation_id"])
        if row["sender_id"] != me:
            raise ChatError("forbidden", "You can only edit your own messages.", 403)
        if row["deleted_for_all"]:
            raise ChatError("gone", "This message was deleted.", 409)
        try:
            automatic = conn.execute("SELECT 1 FROM ai_auto_messages WHERE message_id=?", (message_id,)).fetchone()
        except sqlite3.OperationalError:          # migration 031 not applied yet
            automatic = None
        if automatic:
            raise ChatError("not_editable", "Automatic replies can't be edited. You can delete them.", 400)
        if row["kind"] != "text":
            raise ChatError("not_editable", "Only text messages can be edited.", 400)
        if body != row["body"]:
            n = conn.execute("SELECT COUNT(*) FROM chat_message_edits WHERE message_id=?", (message_id,)).fetchone()[0]
            if n >= MAX_EDITS:
                raise ChatError("too_many_edits", "This message has been edited too many times.", 429)
            conn.execute("INSERT INTO chat_message_edits (message_id, old_body, edited_at) VALUES (?,?,?)",
                         (message_id, row["body"], stamp))
            conn.execute("UPDATE chat_messages SET body=?, edited_at=?, updated_at=? WHERE id=?",
                         (body, stamp, stamp, message_id))
            conn.commit()
        row = conn.execute("SELECT * FROM chat_messages WHERE id=?", (message_id,)).fetchone()
        return _serialize_many(conn, [row], me)[0]


def edit_history(me, message_id):
    """The author's own list of earlier versions (newest first)."""
    with get_db() as conn:
        row = _visible_row(conn, me, message_id)
        if row is None:
            raise ChatError("not_found", "Message not found.", 404)
        _member(conn, me, row["conversation_id"])
        if row["sender_id"] != me:
            raise ChatError("forbidden", "Only the author can see the edit history.", 403)
        return [{"body": r["old_body"], "edited_at": iso_z(r["edited_at"])} for r in conn.execute(
            "SELECT old_body, edited_at FROM chat_message_edits WHERE message_id=? ORDER BY id DESC", (message_id,))]


def hide_for_me(me, message_id):
    """"Delete for me": the other student keeps seeing the message."""
    stamp = now()
    with get_db() as conn:
        row = conn.execute("SELECT conversation_id FROM chat_messages WHERE id=?", (message_id,)).fetchone()
        if row is None:
            raise ChatError("not_found", "Message not found.", 404)
        _member(conn, me, row["conversation_id"])
        conn.execute("INSERT OR IGNORE INTO chat_message_hidden (message_id, student_id, hidden_at) VALUES (?,?,?)",
                     (message_id, me, stamp))
        conn.commit()


def delete_for_everyone(me, message_id):
    stamp = now()
    with get_db() as conn:
        row = _visible_row(conn, me, message_id)
        if row is None:
            raise ChatError("not_found", "Message not found.", 404)
        _member(conn, me, row["conversation_id"])
        if row["sender_id"] != me:
            raise ChatError("forbidden", "You can only delete your own messages.", 403)
        public_id, stored = row["attachment_public_id"], row["attachment_file"]
        conn.execute("UPDATE chat_messages SET deleted_for_all=1, body='', attachment_url=NULL, attachment_public_id=NULL, "
                     "attachment_file=NULL, attachment_name=NULL, attachment_size=NULL, attachment_mime=NULL, "
                     "updated_at=? WHERE id=?", (stamp, message_id))
        conn.execute("DELETE FROM chat_message_edits WHERE message_id=?", (message_id,))   # the old texts go too
        conn.commit()
        if stored:
            chat_files.discard(conn, stored, "chat message deleted for everyone")
            conn.commit()
    if public_id:                                          # after the commit; queued for retry if Cloudinary is down
        image_service.discard_orphan(public_id, "chat message deleted for everyone")


def file_for_download(me, message_id):
    """(absolute path, download name, mime) of a shared document - only for the two people in that chat."""
    with get_db() as conn:
        row = conn.execute("SELECT * FROM chat_messages WHERE id=? AND " + _NOT_HIDDEN, (message_id, me)).fetchone()
        if row is None or row["kind"] not in ("file", "video") or row["deleted_for_all"] or not row["attachment_file"]:
            raise ChatError("not_found", "File not found.", 404)
        _member(conn, me, row["conversation_id"])
        return chat_files.path_of(row["attachment_file"]), row["attachment_name"] or "file", \
            row["attachment_mime"] or "application/octet-stream"


def ack_delivered(student_id, message_id):
    """The recipient's device showed the push for this message. Only 'sent' can move to 'delivered', so a repeat does
    nothing and 'seen' never goes back."""
    stamp = now()
    with get_db() as conn:
        changed = conn.execute(
            "UPDATE chat_messages SET status='delivered', delivered_at=?, updated_at=? WHERE id=? AND status='sent' "
            "AND sender_id!=? AND conversation_id IN (SELECT id FROM chat_conversations WHERE user_low=? OR user_high=?)",
            (stamp, stamp, message_id, student_id, student_id, student_id)).rowcount
        conn.commit()
    return bool(changed)


# ------------------------------------------------------------------ lists & counters
def chat_list(me, readonly=False):
    with get_db() as conn:
        if not readonly:
            _mark_delivered(conn, me)        # the app is open, so everything waiting has "arrived"
            _upsert(conn, me, last_seen_at=now())
            conn.commit()
        convs = conn.execute(
            "SELECT * FROM chat_conversations WHERE user_low=? OR user_high=? ORDER BY last_message_at DESC LIMIT 200",
            (me, me)).fetchall()
        ids = [c["id"] for c in convs]
        marks = ",".join("?" * len(ids)) or "NULL"
        unread = {r[0]: r[1] for r in conn.execute(
            "SELECT conversation_id, COUNT(*) FROM chat_messages WHERE sender_id!=? AND status!='seen' "
            "AND deleted_for_all=0 AND " + _NOT_HIDDEN + " AND conversation_id IN (%s) GROUP BY conversation_id" % marks,
            [me, me] + ids)}
        last = {}
        for r in conn.execute(
                "SELECT m.* FROM chat_messages m WHERE m.id IN (SELECT MAX(id) FROM chat_messages "
                "WHERE " + _NOT_HIDDEN + " AND conversation_id IN (%s) GROUP BY conversation_id)" % marks, [me] + ids):
            last[r["conversation_id"]] = r
        teacher = teacher_row_id(conn)
        items = []
        for c in convs:
            peer = _student(conn, _other(c, me))
            if peer is None:
                continue
            if teacher in (c["user_low"], c["user_high"]) and not conn.execute(
                    "SELECT 1 FROM chat_messages WHERE conversation_id=? LIMIT 1", (c["id"],)).fetchone():
                continue
            priv = settings_service.get(conn, peer["id"])
            m = last.get(c["id"])
            if m is None:
                text = ""
            elif m["deleted_for_all"]:
                text = "This message was deleted"
            elif m["kind"] == "image":
                text = "Photo"
            elif m["kind"] == "video":
                text = "Video"
            elif m["kind"] == "file":
                text = m["attachment_name"] or "File"
            else:
                text = m["body"][:80]
            items.append({
                "id": c["id"], "peer": _peer_card(peer, priv), "unread": unread.get(c["id"], 0),
                "last_at": iso_z(m["created_at"] if m else c["last_message_at"]),
                "last_text": text, "last_kind": m["kind"] if m else "text",
                "last_mine": bool(m and m["sender_id"] == me),
                "last_status": m["status"] if m else None,
                "online": bool(priv.get("chat_show_last_seen", True) and is_online(peer["last_seen_at"])),
            })
    return items


def summary(me, readonly=False):
    """Tiny counter for the nav badge. Calling it also marks incoming messages as delivered."""
    with get_db() as conn:
        if not readonly:
            _mark_delivered(conn, me)
            conn.commit()
        unread = conn.execute(
            "SELECT COUNT(*) FROM chat_messages JOIN chat_conversations c ON c.id=chat_messages.conversation_id "
            "WHERE (c.user_low=? OR c.user_high=?) AND chat_messages.sender_id!=? AND chat_messages.status!='seen' "
            "AND chat_messages.deleted_for_all=0 AND " + _NOT_HIDDEN, (me, me, me, me)).fetchone()[0]
        reqs = conn.execute("SELECT COUNT(*) FROM chat_requests WHERE receiver_id=? AND status='pending'",
                            (me,)).fetchone()[0]
    return {"messages": unread, "requests": reqs}


from backend.services import teacher_identity  # noqa: E402  (imported last: it builds on this module)

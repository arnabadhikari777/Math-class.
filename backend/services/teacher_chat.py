# -*- coding: utf-8 -*-
"""The teacher's side of the EXISTING chat: who the teacher is in the chat tables and which students they can reach.

Messages, receipts, attachments and everything else stay in chat_service.py.
"""
from backend.db.connection import escape_like, get_db
from backend.services import chat_service as chat
from backend.services import image_store, settings_service
from backend.utils.timeutil import now_ist_iso

PER_PAGE = 20


def existing_teacher_id():
    with get_db() as conn:
        return chat.teacher_row_id(conn)


def teacher_id():
    """Id of the teacher's chat identity, created the first time teacher chat is used.

    Blocked, archived, unverified and with an unusable password: it can never log in.
    """
    with get_db() as conn:
        found = chat.teacher_row_id(conn)
        if found is None:
            conn.execute(
                "INSERT OR IGNORE INTO students (name, class_name, email, password_hash, is_verified, is_blocked, "
                "is_archived, registered_at) VALUES ('Owner of the App', 'OTHER', ?, '!', 0, 1, 1, ?)",
                (chat.TEACHER_KEY, now_ist_iso()))
            conn.commit()
            found = chat.teacher_row_id(conn)
    return found


def list_students(me, q="", page=1):
    """Every student who can chat (verified, not blocked, not archived). Privacy switches still apply."""
    term = (q or "").strip()[:40]
    page = max(1, int(page or 1))
    sql = ("SELECT s.id, s.name, s.class_name, s.profile_image_url, p.last_seen_at FROM students s "
           "LEFT JOIN chat_profiles p ON p.student_id=s.id WHERE " + chat._ELIGIBLE)
    args = []
    if term:
        sql += " AND s.name LIKE ? ESCAPE '\\'"
        args.append("%" + escape_like(term) + "%")
    sql += " ORDER BY lower(s.name), s.id LIMIT ? OFFSET ?"
    args += [PER_PAGE + 1, (page - 1) * PER_PAGE]
    out = []
    with get_db() as conn:
        rows = conn.execute(sql, args).fetchall()
        for r in rows[:PER_PAGE]:
            prefs = settings_service.get(conn, r["id"])
            conv = chat._find(conn, me, r["id"])
            show = prefs.get("chat_show_last_seen", True)
            card = {"id": r["id"], "name": r["name"], "class_name": r["class_name"], "is_public": True,
                    "conversation_id": conv["id"] if conv else None,
                    "online": bool(show and chat.is_online(r["last_seen_at"])),
                    "last_seen": chat.iso_z(r["last_seen_at"]) if show else None,
                    "request_sent": False, "request_received": False}
            if prefs.get("chat_show_photo", True) and r["profile_image_url"]:
                card["avatar"] = image_store.thumb(r["profile_image_url"], 96)
            out.append(card)
    return out, len(rows) > PER_PAGE


def start(me, student_id):
    """Open (or create) the teacher's chat with a student. No request is needed for private accounts."""
    with get_db() as conn:
        student = conn.execute("SELECT s.id FROM students s WHERE s.id=? AND " + chat._ELIGIBLE,
                               (student_id,)).fetchone()
        if student is None or student_id == me:
            raise chat.ChatError("not_found", "Student not found.", 404)
        cid = chat._get_or_create(conn, me, student_id)
        conn.commit()
    return cid

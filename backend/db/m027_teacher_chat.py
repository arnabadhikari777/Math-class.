# -*- coding: utf-8 -*-
"""Migration 027 - Teacher chat identity (system student row for Sir).

Creates a non-login system student used as the teacher's identity inside the
existing student-to-student chat tables. Real students never see this account
in People lists. Teacher-authenticated APIs map to this id so messages, receipts,
attachments and status reuse the existing chat storage without a parallel system.
"""
from werkzeug.security import generate_password_hash

TEACHER_CHAT_EMAIL = "__teacher_chat__@system.local"
TEACHER_CHAT_NAME = "Sir"
TEACHER_CHAT_USERNAME = "sir"


def up(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(students)")}
    if "is_system" not in cols:
        conn.execute("ALTER TABLE students ADD COLUMN is_system INTEGER NOT NULL DEFAULT 0")
        cols.add("is_system")

    row = conn.execute(
        "SELECT id FROM students WHERE email=? OR username=? COLLATE NOCASE",
        (TEACHER_CHAT_EMAIL, TEACHER_CHAT_USERNAME),
    ).fetchone()
    if row:
        conn.execute(
            "UPDATE students SET is_system=1, is_verified=1, is_blocked=0, name=? WHERE id=?",
            (TEACHER_CHAT_NAME, row["id"]),
        )
        if "is_archived" in cols:
            conn.execute("UPDATE students SET is_archived=0 WHERE id=?", (row["id"],))
        conn.execute(
            """INSERT OR IGNORE INTO chat_profiles (student_id, is_public, last_seen_at)
               VALUES (?, 1, NULL)""",
            (row["id"],),
        )
        conn.execute(
            "UPDATE chat_profiles SET is_public=1 WHERE student_id=?",
            (row["id"],),
        )
        return "teacher chat identity ensured (existing row id=%s)" % row["id"]

    pw = generate_password_hash("!teacher-chat-system-no-login!")
    cur = conn.execute(
        """INSERT INTO students
           (name, class_name, roll, email, mobile, password_hash,
            is_verified, registered_at, admitted_by_teacher, is_blocked, is_system)
           VALUES (?,?,?,?,?,?,1,datetime('now'),1,0,1)""",
        (TEACHER_CHAT_NAME, "OTHER", "", TEACHER_CHAT_EMAIL, "", pw),
    )
    sid = cur.lastrowid
    if "username" in cols:
        try:
            conn.execute(
                "UPDATE students SET username=? WHERE id=?",
                (TEACHER_CHAT_USERNAME, sid),
            )
        except Exception:
            pass
    conn.execute(
        """INSERT OR IGNORE INTO chat_profiles (student_id, is_public, last_seen_at)
           VALUES (?, 1, NULL)""",
        (sid,),
    )
    return "teacher chat identity created (id=%s)" % sid


def down(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(students)")}
    if "is_system" in cols:
        conn.execute(
            "UPDATE students SET is_system=0 WHERE email=?",
            (TEACHER_CHAT_EMAIL,),
        )
    return "teacher chat is_system flag cleared (row and messages kept)"

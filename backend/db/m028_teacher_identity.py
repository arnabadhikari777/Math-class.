# -*- coding: utf-8 -*-
"""Migration 028 - Teacher chat identity settings (additive).

Name and picture stay in the reserved ``students`` row the teacher already chats as
(name, profile_image_url, profile_image_public_id). Only the name style needs new storage.
The verified badge is NOT stored as editable data: the server derives it from that reserved row.
No id, conversation or message is touched.
"""
TEACHER_KEY = "system:teacher-chat"


def up(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS teacher_chat_identity (
             student_id INTEGER PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE,
             name_font  TEXT NOT NULL DEFAULT 'classic',
             updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    # Only the old built-in default is replaced; a name set any other way is kept.
    n = conn.execute("UPDATE students SET name='Owner of the App' WHERE email=? AND name='Teacher'",
                     (TEACHER_KEY,)).rowcount
    return "teacher_chat_identity ready; default name applied to %d row(s)" % n


def down(conn):
    conn.execute("DROP TABLE IF EXISTS teacher_chat_identity")
    return "teacher_chat_identity dropped (name, picture and messages kept)"

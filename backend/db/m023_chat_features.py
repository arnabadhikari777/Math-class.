# -*- coding: utf-8 -*-
"""Migration 023 - chat features: replies, edits (with history), attachments, "delete for me" (additive).

chat_messages gets nullable / defaulted columns only, so every existing message keeps working unchanged:
  kind ('text' | 'image' | 'file'), reply_to_id, edited_at,
  attachment_url / attachment_public_id (Cloudinary image), attachment_file (private local file name),
  attachment_name / attachment_size / attachment_mime
chat_message_edits   the previous text of every edit (the author can look at it; nothing is overwritten silently)
chat_message_hidden  "delete for me": hides one message for one student only
Safe to run twice.
"""

COLUMNS = (
    ("kind", "TEXT NOT NULL DEFAULT 'text'"),
    ("reply_to_id", "INTEGER"),
    ("edited_at", "TEXT"),
    ("attachment_url", "TEXT"),
    ("attachment_public_id", "TEXT"),
    ("attachment_file", "TEXT"),
    ("attachment_name", "TEXT"),
    ("attachment_size", "INTEGER"),
    ("attachment_mime", "TEXT"),
)


def up(conn):
    have = {r[1] for r in conn.execute("PRAGMA table_info(chat_messages)")}
    added = []
    for col, ddl in COLUMNS:
        if col not in have:
            conn.execute("ALTER TABLE chat_messages ADD COLUMN %s %s" % (col, ddl))
            added.append(col)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS chat_message_edits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
            old_body TEXT NOT NULL,
            edited_at TEXT NOT NULL
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_edits_msg ON chat_message_edits(message_id, id)")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS chat_message_hidden (
            message_id INTEGER NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            hidden_at TEXT NOT NULL,
            PRIMARY KEY (message_id, student_id)
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_hidden_student ON chat_message_hidden(student_id, hidden_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_msg_reply ON chat_messages(reply_to_id)")
    return "chat_messages columns added: %s; chat_message_edits and chat_message_hidden ready" % (", ".join(added) or "none")


def down(conn):
    conn.execute("DROP TABLE IF EXISTS chat_message_hidden")
    conn.execute("DROP TABLE IF EXISTS chat_message_edits")
    return "helper tables dropped (the added chat_messages columns are kept)"

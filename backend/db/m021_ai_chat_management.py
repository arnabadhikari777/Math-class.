# -*- coding: utf-8 -*-
"""Migration 021 - AI chat management: soft delete for conversations (additive).

ai_conversations.deleted_at  NULL = visible. A student "deleting" a chat only hides it from their own list and from
what the AI may recall; the rows stay in the database (nothing is dropped, no message is lost, teacher review is
unchanged). Safe to run twice.
"""


def up(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(ai_conversations)")}
    added = []
    if "deleted_at" not in cols:
        conn.execute("ALTER TABLE ai_conversations ADD COLUMN deleted_at TEXT")
        added.append("deleted_at")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_conv_student_live "
                 "ON ai_conversations(student_id, deleted_at, updated_at)")
    return "ai_conversations: added %s; live-list index ready" % (", ".join(added) or "nothing (already present)")


def down(conn):
    conn.execute("DROP INDEX IF EXISTS idx_ai_conv_student_live")
    return "index dropped (the deleted_at column is kept: SQLite cannot drop columns safely)"

# -*- coding: utf-8 -*-
"""Migration 025 - Clear Chat + teacher controlled recovery (additive: new tables only, safe to rerun).

chat_clears            one row per (conversation, student): everything up to message id ``upto_id`` is cleared FOR THEM
chat_deletion_batches  one deletion lifecycle: pending -> restored, or pending -> purging -> (row removed)
chat_deletion_items    exactly which messages belong to a lifecycle, so newer messages never fall under an old timer
"""


def up(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_clears (
        conversation_id INTEGER NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        upto_id INTEGER NOT NULL,
        cleared_at TEXT NOT NULL,
        PRIMARY KEY (conversation_id, student_id))""")
    # no foreign keys below on purpose: the worker must still find (and clean) a batch if an account was deleted
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_deletion_batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL,
        user_low INTEGER NOT NULL,
        user_high INTEGER NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','restored','purging')),
        first_cleared_at TEXT NOT NULL,
        pending_at TEXT NOT NULL,
        purge_after TEXT NOT NULL,
        backup_name TEXT,
        backup_sha256 TEXT,
        backup_error TEXT,
        restored_at TEXT,
        purge_refs TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_batch_state ON chat_deletion_batches(state, purge_after)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_batch_conv ON chat_deletion_batches(conversation_id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS chat_deletion_items (
        batch_id INTEGER NOT NULL REFERENCES chat_deletion_batches(id) ON DELETE CASCADE,
        message_id INTEGER NOT NULL,
        PRIMARY KEY (batch_id, message_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_item_msg ON chat_deletion_items(message_id)")
    return "chat_clears, chat_deletion_batches, chat_deletion_items ready"


def down(conn):
    for t in ("chat_deletion_items", "chat_deletion_batches", "chat_clears"):
        conn.execute("DROP TABLE IF EXISTS %s" % t)
    return "chat clear/recovery tables dropped (chat messages are not touched)"

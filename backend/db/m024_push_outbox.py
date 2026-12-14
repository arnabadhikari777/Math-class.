# -*- coding: utf-8 -*-
"""Migration 024 - durable Web Push retry queue (additive, safe to rerun)."""


def up(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS push_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        idem_key TEXT NOT NULL UNIQUE,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        subscription_id INTEGER NOT NULL,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        url TEXT NOT NULL,
        tag TEXT NOT NULL,
        message_id INTEGER,
        status TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt_at REAL NOT NULL,
        claimed_at REAL,
        last_error TEXT,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_push_outbox_due ON push_outbox(status, next_attempt_at)")
    return "push_outbox ready"


def down(conn):
    conn.execute("DROP TABLE IF EXISTS push_outbox")
    return "push_outbox dropped"

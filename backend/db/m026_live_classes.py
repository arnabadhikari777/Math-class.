# -*- coding: utf-8 -*-
"""Migration 026 - Google Meet live classes (additive: two new tables, safe to rerun).

google_oauth     one row (id=1): the teacher's Google connection. Tokens are stored ENCRYPTED.
live_classes     one row per class. status: creating -> scheduled -> completed / cancelled
                 ("upcoming" and "live" are derived from the IST start/end times, never stored).
"""


def up(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS google_oauth (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        refresh_token_enc TEXT NOT NULL,
        access_token_enc TEXT,
        access_expires_at REAL NOT NULL DEFAULT 0,
        scopes TEXT,
        account_email TEXT,
        needs_reauth INTEGER NOT NULL DEFAULT 0,
        connected_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS live_classes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_key TEXT NOT NULL UNIQUE,
        space_name TEXT,
        meeting_uri TEXT,
        meeting_code TEXT,
        teacher_id TEXT NOT NULL,
        teacher_name TEXT NOT NULL,
        class_name TEXT NOT NULL DEFAULT '',
        subject TEXT NOT NULL DEFAULT '',
        chapter TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        start_at TEXT NOT NULL,
        end_at TEXT NOT NULL,
        duration_minutes INTEGER NOT NULL DEFAULT 60,
        status TEXT NOT NULL DEFAULT 'creating'
            CHECK (status IN ('creating','scheduled','completed','cancelled')),
        is_mock INTEGER NOT NULL DEFAULT 0,
        ended_at TEXT,
        cancelled_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_live_classes_start ON live_classes(status, start_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_live_classes_class ON live_classes(class_name, start_at)")
    return "google_oauth, live_classes ready"


def down(conn):
    conn.execute("DROP TABLE IF EXISTS live_classes")
    conn.execute("DROP TABLE IF EXISTS google_oauth")
    return "live class tables dropped"

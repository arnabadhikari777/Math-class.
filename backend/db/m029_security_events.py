# -*- coding: utf-8 -*-
"""Migration 029 - security event log (additive).

One new table. No existing table, row, id or file is touched. ``down`` drops ONLY this table (the events are a
log, not user data; the rotating security.log file is not affected).
"""


def up(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS security_events (
             id INTEGER PRIMARY KEY AUTOINCREMENT,
             created_at TEXT NOT NULL,
             kind TEXT NOT NULL,
             severity TEXT NOT NULL DEFAULT 'info',
             actor TEXT NOT NULL DEFAULT '',
             ip TEXT NOT NULL DEFAULT '',
             path TEXT NOT NULL DEFAULT '',
             detail TEXT NOT NULL DEFAULT '')""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_secevents_time ON security_events(created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_secevents_kind ON security_events(kind, created_at)")
    return "security_events table ready"


def down(conn):
    conn.execute("DROP INDEX IF EXISTS idx_secevents_kind")
    conn.execute("DROP INDEX IF EXISTS idx_secevents_time")
    conn.execute("DROP TABLE IF EXISTS security_events")
    return "security_events dropped (no user data touched)"

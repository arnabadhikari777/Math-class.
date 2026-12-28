# -*- coding: utf-8 -*-
"""Migration 030 - one-way camera permissions and sessions (new tables only; no video is ever stored)."""


def up(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS camera_grants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        viewer_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        owner_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, revoked_at INTEGER,
        CHECK (viewer_id != owner_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS camera_sessions (
        id TEXT PRIMARY KEY,
        grant_id INTEGER NOT NULL REFERENCES camera_grants(id) ON DELETE CASCADE,
        viewer_id INTEGER NOT NULL, owner_id INTEGER NOT NULL, status TEXT NOT NULL,
        created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
        approved_at INTEGER, denied_at INTEGER, revoked_at INTEGER, ended_at INTEGER)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_camsess_owner ON camera_sessions(owner_id, status)")
    return "camera tables ready"


def down(conn):
    conn.execute("DROP TABLE IF EXISTS camera_sessions")
    conn.execute("DROP TABLE IF EXISTS camera_grants")
    return "camera tables dropped"

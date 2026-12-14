# -*- coding: utf-8 -*-
"""Migration 020 - student profile editing permission, bio, and a general audit log.

Additive only (nothing dropped, rewritten or deleted) and safe to run twice:
  * students.bio                  nullable text
  * students.profile_edit_enabled 1 = student may edit mobile/bio/picture (default 1, so existing students keep
                                  exactly the access they have today); the teacher can switch it off per student
  * students.profile_updated_at   nullable text
  * audit_log                     who did what to which student (password resets, permission changes, ...).
                                  No foreign key on purpose: the history must survive a deleted student.
"""


def _has_col(conn, table, col):
    return any(r[1] == col for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall())


def _add_col(conn, table, col, ddl):
    if not _has_col(conn, table, col):
        conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, ddl))
        return True
    return False


def up(conn):
    added = []
    for col, ddl in (("bio", "TEXT"),
                     ("profile_edit_enabled", "INTEGER NOT NULL DEFAULT 1"),
                     ("profile_updated_at", "TEXT")):
        if _add_col(conn, "students", col, ddl):
            added.append(col)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_type TEXT NOT NULL,
            actor_label TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL,
            target_student_id INTEGER,
            detail TEXT NOT NULL DEFAULT '',
            ip_address TEXT,
            created_at TEXT NOT NULL
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_target ON audit_log(target_student_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action, id)")
    return "students columns added: %s; audit_log ready" % (", ".join(added) or "none (already present)")


def down(conn):
    # SQLite cannot drop columns safely; the new columns are harmless and kept. Only the new table is removed.
    conn.execute("DROP TABLE IF EXISTS audit_log")
    return "audit_log dropped (students.bio / profile_edit_enabled / profile_updated_at are kept)"

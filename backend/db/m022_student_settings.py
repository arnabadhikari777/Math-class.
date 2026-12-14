# -*- coding: utf-8 -*-
"""Migration 022 - per-student settings (additive, idempotent).

student_settings: one row per student holding a small validated JSON object (theme, AI preferences,
notification switches, ...). A missing row means "all defaults", so nothing has to be back-filled and no
existing data is touched.
"""


def up(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS student_settings (
            student_id INTEGER PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE,
            data TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        )""")
    return "student_settings table ready"


def down(conn):
    conn.execute("DROP TABLE IF EXISTS student_settings")
    return "student_settings dropped"

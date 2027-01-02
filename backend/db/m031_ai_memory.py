# -*- coding: utf-8 -*-
"""Migration 031 - Student AI memory + auto reply (additive: new tables and triggers only, safe to rerun).

The triggers only drop a marker ("this student's memory is stale" / "this message may need an auto reply").
They never change chat data. Qdrant holds DERIVED data and can always be rebuilt from these SQLite tables.
"""

_NOW = "strftime('%Y-%m-%d %H:%M:%f','now')"


def _mark(owner, source=""):
    """DELETE + INSERT on purpose: an outer "INSERT OR IGNORE" would override a conflict clause inside a trigger
    and silently keep the old time stamp."""
    return ("DELETE FROM ai_memory_dirty WHERE owner_id IN (SELECT %s %s); "
            "INSERT INTO ai_memory_dirty (owner_id, marked_at) SELECT %s, %s %s;" % (owner, source, owner, _NOW, source))


def _both(row):
    source = "FROM chat_conversations WHERE id=%s.conversation_id" % row
    return _mark("user_low", source) + " " + _mark("user_high", source)


def _one(expr):
    return _mark(expr)


TRIGGERS = [
    ("aim_msg_ins", "AFTER INSERT ON chat_messages", "", _both("NEW")),
    ("aim_msg_upd", "AFTER UPDATE OF body, deleted_for_all ON chat_messages", "", _both("NEW")),
    ("aim_msg_del", "AFTER DELETE ON chat_messages", "", _both("OLD")),
    ("aim_hide", "AFTER INSERT ON chat_message_hidden", "", _one("NEW.student_id")),
    ("aim_clear_ins", "AFTER INSERT ON chat_clears", "", _one("NEW.student_id")),
    ("aim_clear_upd", "AFTER UPDATE ON chat_clears", "", _one("NEW.student_id")),
    ("aim_set_ins", "AFTER INSERT ON student_settings", "", _one("NEW.student_id")),
    ("aim_set_upd", "AFTER UPDATE ON student_settings", "", _one("NEW.student_id")),
    ("aim_student_del", "AFTER DELETE ON students", "", _one("OLD.id")),
    ("aim_result_ins", "AFTER INSERT ON results", "", _one("NEW.student_id")),
    ("aim_doubt_ins", "AFTER INSERT ON doubts", "", _one("NEW.student_id")),
    ("aim_doubt_upd", "AFTER UPDATE ON doubts", "", _one("NEW.student_id")),
    # settings are stored with json.dumps, so the enabled flag always looks exactly like this
    ("aim_reply_job", "AFTER INSERT ON chat_messages", "WHEN NEW.client_uuid NOT LIKE 'air-%'",
     "INSERT OR IGNORE INTO ai_reply_jobs (message_id, student_id, conversation_id, created_at) "
     "SELECT NEW.id, s.student_id, NEW.conversation_id, " + _NOW + " FROM chat_conversations c "
     "JOIN student_settings s ON s.student_id = CASE WHEN c.user_low=NEW.sender_id THEN c.user_high ELSE c.user_low END "
     "WHERE c.id=NEW.conversation_id AND s.data LIKE '%\"chat_ai_auto_reply\": true%';"),
]


NEEDS = ("students", "chat_messages", "chat_message_hidden", "chat_clears", "chat_conversations",
         "student_settings", "results", "doubts")


def up(conn):
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = [t for t in NEEDS if t not in have]
    if missing:                                   # retried on the next start, after the earlier migrations
        return "SKIP: missing table(s) %s" % ", ".join(missing)
    # no foreign keys on purpose: after an account is deleted the worker must still remove its vectors
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_memory_dirty (
        owner_id INTEGER PRIMARY KEY, marked_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        next_try_at TEXT)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_memory_index (
        owner_id INTEGER NOT NULL, kind TEXT NOT NULL, ref_id INTEGER NOT NULL, text_hash TEXT NOT NULL,
        collection TEXT NOT NULL, indexed_at TEXT NOT NULL, PRIMARY KEY (owner_id, kind, ref_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_reply_jobs (
        message_id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL, conversation_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', reason TEXT, created_at TEXT NOT NULL, done_at TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_reply_status ON ai_reply_jobs(status, created_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_auto_messages (
        message_id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL, conversation_id INTEGER NOT NULL,
        source_message_id INTEGER NOT NULL UNIQUE, created_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS ai_guardian_consent (
        student_id INTEGER PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE, granted_at TEXT NOT NULL)""")
    for name, event, when, body in TRIGGERS:
        conn.execute("CREATE TRIGGER IF NOT EXISTS %s %s %s BEGIN %s END" % (name, event, when, body))
    # existing chat history is picked up too, not only new messages
    conn.execute("INSERT OR IGNORE INTO ai_memory_dirty (owner_id, marked_at) "
                 "SELECT user_low, datetime('now') FROM chat_conversations UNION "
                 "SELECT user_high, datetime('now') FROM chat_conversations")
    return "AI memory tables and triggers ready"


def down(conn):
    # 032's triggers write into ai_memory_dirty. Left behind after that table is dropped, every student update would fail.
    from backend.db import m032_consent
    m032_consent.down(conn)
    for name, _e, _w, _b in TRIGGERS:
        conn.execute("DROP TRIGGER IF EXISTS %s" % name)
    for t in ("ai_memory_dirty", "ai_memory_index", "ai_reply_jobs", "ai_auto_messages", "ai_guardian_consent"):
        conn.execute("DROP TABLE IF EXISTS %s" % t)
    return "AI memory removed (chat messages and results are not touched)"

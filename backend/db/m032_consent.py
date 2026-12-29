"""Migration 032 - consent ledger (additive)."""
# DELETE then INSERT: an outer upsert overrides "OR REPLACE" inside a trigger and would raise UNIQUE errors
def _mark(select, where=""):
    return ("DELETE FROM ai_memory_dirty WHERE owner_id IN (SELECT %s%s); "
            "INSERT INTO ai_memory_dirty (owner_id,marked_at) SELECT %s, strftime('%%Y-%%m-%%d %%H:%%M:%%f','now')%s;"
            % (select, where, select, where))


def up(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='ai_memory_dirty'").fetchone():
        return "SKIP: run 031 first"
    conn.execute("CREATE TABLE IF NOT EXISTS consent_events (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                 "student_id INTEGER NOT NULL, kind TEXT NOT NULL, granted INTEGER NOT NULL, "
                 "version TEXT NOT NULL, created_at TEXT NOT NULL)")
    body = _mark("NEW.student_id")
    for col, other in (("user_low", "user_high"), ("user_high", "user_low")):   # peers must be re-synced too
        body += _mark(other, " FROM chat_conversations WHERE %s=NEW.student_id" % col)
    conn.execute("CREATE TRIGGER IF NOT EXISTS consent_dirty AFTER INSERT ON consent_events BEGIN %s END" % body)
    for name, event, key in (("set_ins", "AFTER INSERT ON student_settings", "student_id"),
                             ("set_upd", "AFTER UPDATE ON student_settings", "student_id"),
                             ("stu_upd", "AFTER UPDATE OF is_blocked, is_archived, is_verified ON students", "id")):
        body = "".join(_mark(other, " FROM chat_conversations WHERE %s=NEW.%s" % (col, key))
                       for col, other in (("user_low", "user_high"), ("user_high", "user_low")))
        conn.execute("CREATE TRIGGER IF NOT EXISTS consent_peer_%s %s BEGIN %s END" % (name, event, body))
    conn.execute("INSERT OR IGNORE INTO ai_memory_dirty (owner_id,marked_at) SELECT id, datetime('now') FROM students")
    return "consent ledger ready"


def down(conn):
    conn.execute("DROP TRIGGER IF EXISTS consent_dirty")      # ledger rows are kept as audit history
    for name in ("set_ins", "set_upd", "stu_upd"):
        conn.execute("DROP TRIGGER IF EXISTS consent_peer_%s" % name)
    return "trigger removed"

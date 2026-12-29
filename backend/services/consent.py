"""Versioned, append-only consent ledger. No record means no consent."""
VERSION = "2026-12-29"
KINDS = ("terms", "ai_processing", "auto_reply")


def record(conn, sid, kind, granted):
    if kind not in KINDS:
        raise ValueError(kind)
    conn.execute("INSERT INTO consent_events (student_id,kind,granted,version,created_at) "
                 "VALUES (?,?,?,?,datetime('now'))", (sid, kind, int(bool(granted)), VERSION))


def active(conn, sid, kind):
    r = conn.execute("SELECT granted, version FROM consent_events WHERE student_id=? AND kind=? "
                     "ORDER BY id DESC LIMIT 1", (sid, kind)).fetchone()
    return bool(r and r[0] and r[1] == VERSION)

"""Migration 026: private per-student contact nicknames (new table only)."""
def up(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS student_contact_names (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      owner_student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
      target_student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
      nickname TEXT NOT NULL,
      created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      UNIQUE (owner_student_id, target_student_id))""")
    return "student_contact_names ready"

def down(conn):
    conn.execute("DROP TABLE IF EXISTS student_contact_names")
    return "student_contact_names dropped"

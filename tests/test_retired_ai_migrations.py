# -*- coding: utf-8 -*-
"""AI Auto Reply was removed, but a database that ran migrations 031/032 still holds their tables and triggers.
These tests keep such a database working, and keep the two retired migration files safe (their SQL is built from
constants only, which is why they are on tests/security_sql_review.json)."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import ast, sqlite3, unittest  # noqa: E402,E401

from appcase import AppCase, ROOT  # noqa: E402


class RetiredSql(unittest.TestCase):
    def test_no_outside_input_can_reach_the_sql(self):
        for name in ("m031_ai_memory.py", "m032_consent.py"):
            tree = ast.parse(open(_os.path.join(ROOT, "backend", "db", name), encoding="utf-8").read())
            imported = [a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names]
            self.assertTrue(set(imported) <= {"m032_consent"}, "%s imports %s" % (name, imported))
            for fn in tree.body:
                if isinstance(fn, ast.FunctionDef) and fn.name in ("up", "down"):
                    self.assertEqual([a.arg for a in fn.args.args], ["conn"])

    def test_they_are_not_run_for_new_installations(self):
        from backend.db import migrations
        self.assertFalse([m for m in migrations.MIGRATIONS if m[0].startswith(("031", "032"))])


class LeftoverDatabase(AppCase):
    def test_old_triggers_do_not_break_the_site_and_can_be_removed(self):
        from backend.db import m031_ai_memory, m032_consent
        c = sqlite3.connect(self.db)
        c.row_factory = sqlite3.Row
        m031_ai_memory.up(c)
        m032_consent.up(c)
        c.commit()
        c.execute("UPDATE students SET is_blocked=1 WHERE id=?", (self.stu,))
        c.execute("UPDATE students SET is_blocked=0 WHERE id=?", (self.stu,))
        c.commit()
        self.assertEqual(self.student().get("/dashboard", follow_redirects=True).status_code, 200)
        self.assertEqual(self.student().get("/settings").status_code, 200)
        m031_ai_memory.down(c)          # on its own, as the old guide describes
        c.commit()
        left = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' "
                                        "AND (name LIKE 'aim_%' OR name LIKE 'consent_%')")]
        self.assertEqual(left, [])
        c.execute("UPDATE students SET is_blocked=0 WHERE id=?", (self.stu,))   # used to fail: no such table
        c.close()


if __name__ == "__main__":
    unittest.main()

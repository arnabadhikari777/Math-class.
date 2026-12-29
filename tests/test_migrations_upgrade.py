# -*- coding: utf-8 -*-
"""Upgrade safety: a database that is at migration 019 (the state before this upgrade) with real-looking data is
migrated to the latest version. Every existing row must survive unchanged, new columns get safe defaults, a failing
migration rolls back cleanly, and running the migrations twice changes nothing."""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("FORCE_HTTPS", "0")

from backend.db import migrations  # noqa: E402
import legacy  # noqa: E402

NEW_IDS = ("020_profile_permissions", "021_ai_chat_management", "022_student_settings", "023_chat_features",
           "031_ai_memory", "032_consent")


class UpgradeKeepsData(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="upgrade-")
        self.db = os.path.join(self.dir, "database.db")
        shutil.copy(legacy.FIXTURE, self.db)
        old = [m for m in migrations.MIGRATIONS if m[0] not in NEW_IDS]
        with mock.patch.object(migrations, "MIGRATIONS", old):
            report = migrations.run_pending(self.db, backup=False)
        self.assertFalse([r for r in report if "FAILED" in str(r[1])], report)
        self.seed()
        self.before = self.snapshot()
        c = sqlite3.connect(self.db)
        self.fk_before = [tuple(r) for r in c.execute("PRAGMA foreign_key_check")]     # the hand-made seed has one dangling version_id
        c.close()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def seed(self):
        c = sqlite3.connect(self.db)
        c.execute("PRAGMA foreign_keys=OFF")
        c.execute("INSERT INTO students (id,name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version,profile_image_url,profile_image_public_id) "
                  "VALUES (1,'অর্ণব অধিকারী','TEN','1','a@x.in','9000000001','pbkdf2:sha256:HASH-A',1,'2026-01-01',0,3,'https://res.cloudinary.com/d/a.png','arnab/avatars/a')")
        c.execute("INSERT INTO students (id,name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version) "
                  "VALUES (2,'Riya Sen','TEN','2','r@x.in','9000000002','pbkdf2:sha256:HASH-B',1,'2026-01-01',0,0)")
        c.execute("INSERT INTO tests (id,title,subject,class_name,duration_minutes,is_active,created_at,status,result_release) VALUES (1,'Algebra 1','Maths','TEN',30,1,'2026-02-01','published','immediate')")
        c.execute("INSERT INTO exam_attempts (id,test_id,student_id,attempt_no,status,started_at,deadline_at,submitted_at,score,total_marks,is_counted,duration_seconds,grace_seconds,version_id) VALUES (1,1,1,1,'submitted','2026-02-01','2026-02-01','2026-02-01',18,20,1,1800,0,0)")
        c.execute("INSERT INTO results (id,test_id,student_id,score,total_marks,submitted_at,attempt_id,correct_count,wrong_count,unanswered_count) VALUES (1,1,1,18,20,'2026-02-01',1,9,1,0)")
        c.execute("INSERT INTO answers (result_id,attempt_id,question_id,position,question_text,option_a,option_b,option_c,option_d,correct_option,marks,negative_marks,selected_option,is_correct,marks_awarded) VALUES (1,1,0,0,'What is 2+2?','1','2','3','4','D',2,0,'C',0,0)")
        c.execute("INSERT INTO ai_conversations (id,student_id,title,created_at,updated_at) VALUES (1,1,'Old AI chat','2026-03-01','2026-03-01')")
        c.execute("INSERT INTO ai_messages (conversation_id,role,content,created_at) VALUES (1,'user','Explain roots','2026-03-01')")
        c.execute("INSERT INTO ai_messages (conversation_id,role,content,created_at) VALUES (1,'assistant','Roots are ...','2026-03-01')")
        c.execute("INSERT INTO chat_conversations (id,user_low,user_high,last_message_at,created_at) VALUES (1,1,2,'2026-03-02','2026-03-01')")
        c.execute("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at,status) VALUES (1,1,'hello','old-uuid-0000000001','2026-03-02 10:00:00','2026-03-02 10:00:00','seen')")
        c.execute("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at,status,deleted_for_all) VALUES (1,2,'','old-uuid-0000000002','2026-03-02 10:01:00','2026-03-02 10:01:00','delivered',1)")
        c.execute("INSERT INTO notifications (student_id,title,message,notif_type,link,created_at) VALUES (1,'Hi','m','chat','/chat/1','2026-03-02')")
        c.execute("INSERT INTO doubts (student_id,subject,question,teacher_answer,image_url,image_public_id,created_at) VALUES (1,'Maths','Why?','Because','https://res.cloudinary.com/d/q.png','arnab/doubts/q','2026-03-03')")
        c.commit(); c.close()

    def snapshot(self):
        c = sqlite3.connect(self.db)
        snap = {}
        for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
            cols = [r[1] for r in c.execute("PRAGMA table_info(%s)" % t)]
            snap[t] = (cols, c.execute("SELECT %s FROM %s ORDER BY rowid" % (",".join('"%s"' % x for x in cols), t)).fetchall())
        c.close()
        return snap

    def upgrade(self, backup=True):
        return migrations.run_pending(self.db, backup=backup)

    def test_01_every_existing_row_survives_unchanged(self):
        report = self.upgrade()
        self.assertEqual([r[0] for r in report if r[0] != "backup" and "FAILED" not in str(r[1])], list(NEW_IDS), report)
        c = sqlite3.connect(self.db)
        for table, (cols, rows) in self.before.items():
            if table == "schema_migrations":        # the bookkeeping table is expected to gain rows
                continue
            now = c.execute("SELECT %s FROM %s ORDER BY rowid" % (",".join('"%s"' % x for x in cols), table)).fetchall()
            self.assertEqual(now, rows, "table %s changed during the upgrade" % table)
        self.assertGreater(sum(len(r) for _, r in self.before.values()), 15)       # the seed really had data
        c.close()

    def test_02_new_columns_have_safe_defaults_for_old_rows(self):
        self.upgrade()
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row
        for s in c.execute("SELECT * FROM students"):
            self.assertEqual((s["profile_edit_enabled"], s["bio"]), (1, None))       # students keep editing access they have today
        for m in c.execute("SELECT * FROM chat_messages"):
            self.assertEqual((m["kind"], m["reply_to_id"], m["edited_at"], m["attachment_url"]), ("text", None, None, None))
        self.assertIsNone(c.execute("SELECT deleted_at FROM ai_conversations").fetchone()[0])
        self.assertEqual(c.execute("SELECT COUNT(*) FROM student_settings").fetchone()[0], 0)    # defaults apply, nothing invented
        self.assertEqual(c.execute("SELECT password_hash FROM students WHERE id=1").fetchone()[0], "pbkdf2:sha256:HASH-A")
        self.assertEqual([tuple(r) for r in c.execute("PRAGMA foreign_key_check")], self.fk_before)   # the upgrade adds no broken references
        self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        c.close()

    def test_03_a_backup_is_taken_first_and_matches_the_old_data(self):
        report = self.upgrade()
        path = dict(report)["backup"]
        self.assertTrue(os.path.isfile(path))
        b = sqlite3.connect(path)
        self.assertEqual(b.execute("SELECT COUNT(*) FROM students").fetchone()[0], 2)
        self.assertNotIn("student_settings", [r[0] for r in b.execute("SELECT name FROM sqlite_master")])
        b.close()

    def test_04_running_twice_is_a_no_op(self):
        self.upgrade()
        after_first = self.snapshot()
        self.assertEqual(self.upgrade(), [])
        self.assertEqual(self.snapshot(), after_first)

    def test_05_a_failing_migration_rolls_back_cleanly_and_keeps_all_data(self):
        def boom(conn):
            conn.execute("CREATE TABLE half_done (x INTEGER)")        # would be left behind without a rollback
            raise RuntimeError("simulated failure")
        patched = [(m[0], m[1], boom if m[0] == "022_student_settings" else m[2], m[3]) for m in migrations.MIGRATIONS]
        with mock.patch.object(migrations, "MIGRATIONS", patched):
            report = migrations.run_pending(self.db)
        failed = [r for r in report if "FAILED" in str(r[1])]
        self.assertEqual([f[0] for f in failed], ["022_student_settings"])
        c = sqlite3.connect(self.db)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("half_done", tables)
        self.assertNotIn("student_settings", tables)
        self.assertNotIn("022_student_settings", [r[0] for r in c.execute("SELECT id FROM schema_migrations")])
        for table, (cols, rows) in self.before.items():
            if table == "schema_migrations":
                continue
            self.assertEqual(c.execute("SELECT %s FROM %s ORDER BY rowid" % (",".join('"%s"' % x for x in cols), table)).fetchall(), rows, table)
        c.close()
        self.assertEqual([r[0] for r in migrations.run_pending(self.db, backup=False)],
                         ["022_student_settings", "031_ai_memory", "032_consent"])   # both retried; 031 waits for 022

    def test_06_rollback_of_new_migrations_is_non_destructive(self):
        self.upgrade()
        for mid in reversed(NEW_IDS):
            migrations.rollback(self.db, mid, backup=False)
        c = sqlite3.connect(self.db)
        for table, (cols, rows) in self.before.items():
            if table == "schema_migrations":
                continue
            self.assertEqual(c.execute("SELECT %s FROM %s ORDER BY rowid" % (",".join('"%s"' % x for x in cols), table)).fetchall(), rows, table)
        c.close()


if __name__ == "__main__":
    unittest.main()

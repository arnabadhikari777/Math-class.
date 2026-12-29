# -*- coding: utf-8 -*-
"""Web Push queue, TTLs, AI names, custom usernames, permanent delete and the student list."""
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest import mock

from appcase import AppCase, CSRF


class Resp:
    def __init__(self, status, headers=None):
        self.status_code, self.headers = status, headers or {}


class Upgrade(AppCase):
    def setUp(self):
        from backend import config
        from backend.services import push_service
        self.config, self.ps = config, push_service
        self.sent, self.fail = [], []
        for p in (mock.patch.object(push_service, "PUSH_ENABLED", True),
                  mock.patch.object(push_service, "WEBPUSH_OK", True),
                  mock.patch.object(push_service, "webpush", self.fake, create=True)):
            p.start()
            self.addCleanup(p.stop)
        for table in ("push_outbox", "push_subscriptions", "notifications", "rate_limits"):
            try:
                self.x("DELETE FROM %s" % table)
            except sqlite3.OperationalError:
                pass

    def fake(self, **kw):
        self.sent.append(kw)
        if self.fail:
            e = self.fail.pop(0)
            if isinstance(e, int) or isinstance(e, tuple):
                status, headers = e if isinstance(e, tuple) else (e, {})
                err = Exception("push failed")
                err.response = Resp(status, headers)
                raise err
            raise e

    def x(self, sql, *a):
        c = sqlite3.connect(self.db)
        c.execute("PRAGMA foreign_keys=ON")
        try:
            cur = c.execute(sql, a)
            c.commit()
            return cur.lastrowid
        finally:
            c.close()

    def device(self, name, sid=None):
        return self.x("INSERT INTO push_subscriptions (student_id,class_name,endpoint,p256dh,auth,created_at) "
                      "VALUES (?,?,?,?,?,?)", sid or self.stu, "TEN",
                      "https://updates.push.services.mozilla.com/wpush/v2/" + name, "k" * 80, "a" * 22, "d")

    def queue(self, kind="chat", key="e1"):
        from backend.db.connection import get_db
        with get_db() as conn:
            self.ps.enqueue(conn, "t", "You have a new message.", "/chat/1", student_id=self.stu,
                            kind=kind, event_key=key)
            conn.commit()

    def jobs(self):
        return self.q("SELECT * FROM push_outbox ORDER BY id")

    def test_defaults_and_separate_ttls(self):
        self.assertEqual((self.config.CHAT_PUSH_TTL_SECONDS, self.config.ANNOUNCEMENT_PUSH_TTL_SECONDS), (259200, 259200))
        with mock.patch.object(self.config, "CHAT_PUSH_TTL_SECONDS", 111), \
                mock.patch.object(self.config, "ANNOUNCEMENT_PUSH_TTL_SECONDS", 222):
            self.device("a")
            self.queue("chat", "c")
            self.queue("announcement", "n")
            self.ps.process_due()
        self.assertEqual([k["ttl"] for k in self.sent], [111, 222])

    def test_environment_is_validated(self):
        code = ("from backend import config as c;print(c.CHAT_PUSH_TTL_SECONDS,c.ANNOUNCEMENT_PUSH_TTL_SECONDS,"
                "c.PUSH_RETRY_BATCH_SIZE,c.PUSH_ENABLED)")
        env = dict(os.environ, CHAT_PUSH_TTL_SECONDS="600", ANNOUNCEMENT_PUSH_TTL_SECONDS="-5",
                   PUSH_RETRY_BATCH_SIZE="abc", PUSH_ENABLED="false", VAPID_PUBLIC_KEY="a",
                   VAPID_PRIVATE_KEY="b", VAPID_CLAIMS_EMAIL="c@d.e")
        out = subprocess.check_output([sys.executable, "-c", code], cwd=self.proj, env=env, text=True)
        self.assertEqual(out.split(), ["600", "259200", "50", "False"])

    def test_duplicates_devices_and_persistence(self):
        self.device("a")
        self.device("b")
        self.queue()
        self.queue()
        self.assertEqual(len(self.jobs()), 2)                      # one per device, kept in the database
        self.fail = [410]
        self.ps.process_due()
        self.assertEqual([j["status"] for j in self.jobs()], ["gone", "sent"])
        self.assertEqual(len(self.q("SELECT id FROM push_subscriptions")), 1)
        self.ps.process_due()
        self.assertEqual(len(self.sent), 2)                        # accepted pushes are never resent

    def test_retry_policy(self):
        self.device("a")
        self.queue()
        self.fail = [(429, {"Retry-After": "5000"})]
        before = time.time()
        self.ps.process_due()
        job = self.jobs()[0]
        self.assertEqual((job["status"], job["attempts"]), ("pending", 1))
        self.assertGreaterEqual(job["next_attempt_at"], before + 4999)
        with mock.patch.object(self.config, "PUSH_RETRY_MAX_ATTEMPTS", 3):
            for failure in (503, TimeoutError()):
                self.x("UPDATE push_outbox SET next_attempt_at=0")
                self.fail = [failure]
                self.ps.process_due()
        self.assertEqual((self.jobs()[0]["status"], self.jobs()[0]["attempts"]), ("failed", 3))
        self.assertEqual(len(self.q("SELECT id FROM push_subscriptions")), 1)

    def test_permanent_error_keeps_subscription(self):
        self.device("a")
        self.queue()
        self.fail = [403]
        self.ps.process_due()
        self.assertEqual(self.jobs()[0]["status"], "failed")
        self.assertEqual(len(self.q("SELECT id FROM push_subscriptions")), 1)

    def test_batch_is_bounded_and_claim_is_exclusive(self):
        for n in "abc":
            self.device(n)
        self.queue()
        self.assertEqual(self.ps.process_due(limit=2), 2)
        self.assertIsNotNone(self.ps._claim())
        self.assertIsNone(self.ps._claim())

    def test_preference_and_master_switch(self):
        self.device("a")
        self.x("INSERT OR REPLACE INTO student_settings (student_id,data,updated_at) VALUES (?,?,?)",
               self.stu, json.dumps({"notif_push": False}), "d")
        self.queue()
        self.assertEqual(len(self.jobs()), 0)
        self.x("DELETE FROM student_settings")
        from backend.services import notification_service as ns
        with mock.patch.object(self.ps, "PUSH_ENABLED", False):
            ns.create_notification("t", "m", "notice", "TEN", "/dashboard", event_key="ann-1")
        self.assertEqual(len(self.q("SELECT id FROM notifications")), 1)
        self.assertEqual(len(self.jobs()), 0)

    def test_teacher_announcement_once(self):
        self.device("a")
        t = self.teacher()
        for _ in range(2):
            t.post("/teacher/announcements", data={"title": "Holiday", "content": "No class", "class_name": "",
                                                   "csrf_token": CSRF}).close()
        self.assertEqual(len(self.q("SELECT id FROM announcements WHERE title='Holiday'")), 1)
        self.assertEqual([j["kind"] for j in self.jobs()], ["announcement"])

    def test_chat_preview_and_active_suppression(self):
        other = self.x("INSERT INTO students (name,class_name,email,password_hash,is_verified,registered_at) "
                       "VALUES ('Mita Roy','TEN','m@t.local','x',1,'d')")
        cid = self.x("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)",
                     min(self.stu, other), max(self.stu, other), "d", "d")
        self.device("a")
        from backend.services import chat_service
        chat_service.send_text(other, cid, "uuid-secret-0001", "top secret")
        self.assertIn("You have a new message.", self.sent[0]["data"])
        self.assertNotIn("top secret", self.sent[0]["data"])
        self.x("INSERT OR REPLACE INTO chat_profiles (student_id,active_conv_id,active_at) VALUES (?,?,?)",
               self.stu, cid, chat_service.now())
        chat_service.send_text(other, cid, "uuid-secret-0002", "again")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.q("SELECT id FROM chat_messages")), 2)

    def test_names_are_restored_exactly(self):
        from backend.ai import names
        for student in ("Rahul Das", "রাহুল দাস", "Ayan  O'Neil-Roy Jr.", "Riya রায়", "McKAY <b>"):
            for ai in ("Anubhab Dutta", "Arnab স্যার"):
                sent = names.mask("Hi %s, I am %s." % (student, ai), student, ai)
                self.assertNotIn(student, sent)
                answer = "নমস্কার [[STUDENT_NAME]], আমি {{ AI\\_NAME }}।"
                self.assertEqual(names.restore(answer, student, ai), "নমস্কার %s, আমি %s।" % (student, ai))
        self.assertEqual(names.mask("Algebra", "Al", "X"), "Algebra")

    def register(self, email, username, name="Tina Sen"):
        self.x("DELETE FROM rate_limits") if self.q("SELECT 1 FROM sqlite_master WHERE name='rate_limits'") else None
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s["_csrf_token"] = CSRF
        with mock.patch("backend.routes.web.auth.create_and_send_otp", return_value=(True, "sent", None)):
            r = cl.post("/register", data={"accept_terms": "1", "csrf_token": CSRF, "name": name, "class_name": "TEN", "email": email,
                                          "mobile": "9876543210", "password": "Passw0rd99",
                                          "confirm_password": "Passw0rd99", "username": username})
        row = self.q("SELECT username FROM students WHERE email=?", email)
        return r, (row[0][0] if row else None)

    def test_usernames(self):
        self.assertEqual(self.register("a@u.local", "Tina_01")[1], "tina_01")
        self.assertIsNone(self.register("b@u.local", "TINA_01")[1])       # taken: no account, no silent change
        self.assertIsNone(self.register("c@u.local", "<script>")[1])
        self.assertIsNone(self.register("d@u.local", "student7")[1])
        self.assertEqual(self.register("e@u.local", "")[1], "tinasen")
        self.assertEqual(self.register("f@u.local", "")[1], "tinasen2")

    def test_permanent_delete_and_student_list(self):
        sid = self.x("INSERT INTO students (name,class_name,email,password_hash,is_verified,registered_at,username) "
                     "VALUES ('Gone One','TEN','g@t.local','x',1,'d','goneone')")
        t = self.teacher()
        page = t.get("/teacher/students").get_data(as_text=True)
        for label in ("Edit", "History", "Lock editing", "Login as", "Block", "Archive", "@goneone", "⋮ More"):
            self.assertIn(label, page)
        url = "/teacher/students/%d/delete" % sid
        self.x("INSERT INTO notifications (title,message,created_at,student_id) VALUES ('p','m','d',?)", sid)
        self.x("UPDATE students SET is_archived=1 WHERE id=?", sid)
        self.assertNotEqual(self.app.test_client().post(url, data={"confirm_name": "g@t.local"}).status_code, 200)
        t.post(url, data={"confirm_name": "wrong", "csrf_token": CSRF})
        self.assertTrue(self.q("SELECT 1 FROM students WHERE id=?", sid))
        t.post(url, data={"confirm_name": "g@t.local", "csrf_token": CSRF})
        self.assertFalse(self.q("SELECT 1 FROM students WHERE id=?", sid))
        self.assertFalse(self.q("SELECT 1 FROM notifications WHERE student_id=?", sid))


if __name__ == "__main__":
    unittest.main()

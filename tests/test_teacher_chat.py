# -*- coding: utf-8 -*-
"""Teacher side of the chat: access, messaging, authorization, attachments, and the reserved identity staying hidden."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import io  # noqa: E402
import unittest  # noqa: E402
import uuid  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

PDF = b"%PDF-1.4\n" + b"0" * 200
T, S = "/api/teacher-chat", "/api/chat"


class TeacherChat(AppCase):
    def setUp(self):
        self.t, self.s = self.teacher(), self.student()
        self.t.get(T + "/summary")
        r = self.post_json(self.t, T + "/start", {"student_id": self.stu})
        self.cid = r.get_json()["data"]["conversation_id"]

    def post_json(self, cl, url, body):
        return cl.post(url, json=body, headers={"X-CSRFToken": CSRF})

    def say(self, cl, api, text, **extra):
        body = dict(uuid=uuid.uuid4().hex[:20], body=text, **extra)
        r = self.post_json(cl, "%s/c/%d/messages" % (api, self.cid), body)
        self.assertIn(r.status_code, (200, 201), r.get_json())
        return r.get_json()["data"]["message"]

    def msgs(self, cl, api):
        return cl.get("%s/c/%d/messages" % (api, self.cid)).get_json()["data"]["messages"]

    def teacher_row(self):
        return self.q("SELECT * FROM students WHERE email='system:teacher-chat'")

    def test_dashboard_button_and_pages(self):
        page = self.t.get("/teacher/dashboard").get_data(as_text=True)
        self.assertIn('href="/teacher/chat"', page)
        for url in ("/teacher/chat", "/teacher/chat/%d" % self.cid):
            html = self.t.get(url).get_data(as_text=True)
            self.assertIn('id="chatApp"', html)
            self.assertIn('content="/api/teacher-chat"', html)
        self.assertNotIn("teacher-chat", self.s.get("/chat").get_data(as_text=True))

    def test_two_way_messages_receipts_reply_edit_delete(self):
        first = self.say(self.t, T, "Hello Sam")
        chats = self.s.get(S + "/chats").get_json()["data"]["chats"]
        self.assertIn("Owner of the App", [c["peer"]["name"] for c in chats])
        self.s.post(S + "/c/%d/seen" % self.cid, json={}, headers={"X-CSRFToken": CSRF})
        self.assertEqual(self.msgs(self.t, T)[-1]["status"], "seen")
        answer = self.say(self.s, S, "Hello Sir", reply_to=first["id"])
        self.assertEqual(self.msgs(self.t, T)[-1]["body"], "Hello Sir")
        self.assertEqual(self.t.get(T + "/summary").get_json()["data"]["messages"], 1)
        mine = self.say(self.t, T, "typo")
        r = self.post_json(self.t, T + "/messages/%d/edit" % mine["id"], {"body": "fixed"})
        self.assertEqual(r.get_json()["data"]["message"]["body"], "fixed")
        r = self.post_json(self.t, T + "/messages/%d/delete" % answer["id"], {})
        self.assertEqual(r.status_code, 403)                       # only the author may delete for everyone
        self.assertEqual(self.post_json(self.t, T + "/messages/%d/delete" % mine["id"], {}).status_code, 200)
        self.assertEqual(self.q("SELECT COUNT(*) FROM notifications WHERE student_id=?", self.teacher_row()[0]["id"])[0][0], 0)

    def test_attachments_are_limited_to_the_two_participants(self):
        r = self.t.post(T + "/c/%d/attachments" % self.cid, headers={"X-CSRFToken": CSRF},
                        data={"file": (io.BytesIO(PDF), "sheet.pdf"), "uuid": uuid.uuid4().hex[:20]},
                        content_type="multipart/form-data")
        self.assertEqual(r.status_code, 201, r.get_json())
        mid = r.get_json()["data"]["message"]["id"]
        self.assertEqual(r.get_json()["data"]["message"]["attachment"]["url"], "%s/messages/%d/file" % (T, mid))
        self.assertEqual(self.msgs(self.s, S)[-1]["attachment"]["url"], "%s/messages/%d/file" % (S, mid))
        self.assertEqual(self.t.get("%s/messages/%d/file" % (T, mid)).data, PDF)
        self.assertEqual(self.s.get("%s/messages/%d/file" % (S, mid)).data, PDF)
        anon = self.app.test_client()
        self.assertEqual(anon.get("%s/messages/%d/file" % (T, mid)).status_code, 401)
        self.assertEqual(self.s.get("%s/messages/%d/file" % (T, mid)).status_code, 403)

    def test_teacher_cannot_touch_a_student_to_student_chat(self):
        other = self.x("INSERT INTO students (name,class_name,email,password_hash,is_verified,registered_at) "
                       "VALUES ('Mia','TEN','%s@t.local','!',1,'2026-01-01')" % uuid.uuid4().hex)
        private = self.x("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) "
                         "VALUES (?,?,'2026-01-01','2026-01-01')", min(other, self.stu), max(other, self.stu))
        mid = self.x("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at) "
                     "VALUES (?,?,'secret',?,'2026-01-01','2026-01-01')", private, self.stu, uuid.uuid4().hex[:20])
        for url in ("/c/%d/messages" % private, "/c/%d/poll" % private, "/messages/%d/history" % mid):
            self.assertIn(self.t.get(T + url).status_code, (403, 404), url)
        for url in ("/c/%d/seen" % private, "/c/%d/clear" % private, "/messages/%d/hide" % mid,
                    "/messages/%d/delete" % mid):
            self.assertIn(self.post_json(self.t, T + url, {}).status_code, (403, 404), url)
        self.assertEqual(self.t.get("/teacher/chat/%d" % private).status_code, 404)

    def test_authentication_and_csrf(self):
        anon = self.app.test_client()
        self.assertEqual(anon.get(T + "/chats").status_code, 401)
        self.assertEqual(self.s.get(T + "/chats").status_code, 403)
        self.assertEqual(self.s.get("/teacher/chat").status_code, 302)
        self.assertEqual(self.t.get(S + "/chats").status_code, 401)        # student API still needs a student
        r = self.t.post(T + "/c/%d/messages" % self.cid, json={"uuid": "abcdefgh1", "body": "x"})
        self.assertEqual(r.status_code, 400)
        imp = self.app.test_client()
        with imp.session_transaction() as s:
            s.update(student_id=self.stu, sv=0, impersonating=True, impersonation_started="2999-01-01T00:00:00")
        self.assertEqual(imp.get(T + "/chats").status_code, 403)

    def test_identity_is_hidden_and_protected(self):
        tid = self.teacher_row()[0]["id"]
        self.assertEqual(len(self.teacher_row()), 1)
        people = self.s.get(S + "/people").get_json()["data"]["people"]
        self.assertNotIn(tid, [p["id"] for p in people])
        self.assertEqual(self.post_json(self.s, S + "/start", {"student_id": tid}).status_code, 404)
        self.assertNotIn(tid, [p["id"] for p in self.t.get(T + "/people").get_json()["data"]["people"]])
        for url in ("/teacher/students", "/teacher/students?status=archived", "/teacher/students/export"):
            self.assertNotIn("system:teacher-chat", self.t.get(url).get_data(as_text=True), url)
        self.assertEqual(self.t.get("/teacher/students/%d/edit" % tid).status_code, 404)
        self.assertEqual(self.post_json(self.t, "/teacher/students/%d/delete" % tid, {}).status_code, 404)

    def x(self, sql, *a):
        import sqlite3
        c = sqlite3.connect(self.db)
        cur = c.execute(sql, a)
        c.commit()
        c.close()
        return cur.lastrowid


if __name__ == "__main__":
    unittest.main()

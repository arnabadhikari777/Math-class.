# -*- coding: utf-8 -*-
"""SECURITY UPGRADE - Layers 2 and 5: IDOR, parameter tampering, role separation, HTTP-method abuse and an
authentication/authorisation matrix over EVERY route of the application (anonymous / student / teacher)."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import json  # noqa: E402
import re  # noqa: E402
import sqlite3  # noqa: E402
import unittest  # noqa: E402
from datetime import datetime  # noqa: E402

from werkzeug.security import generate_password_hash  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

NOW = datetime.now().isoformat()
PUBLIC = {"/", "/login", "/register", "/terms", "/privacy", "/verify-otp", "/resend-otp", "/forgot-password", "/forgot-password/resend",
          "/reset-password", "/contact", "/download", "/logout", "/manifest.json", "/sw.js", "/api/v1/csrf",
          "/api/v1/health", "/api/v1/session", "/api/push/public-key", "/api/chat/push-ack", "/teacher/login", "/teacher/logout"}
TEACHER_PREFIXES = ("/teacher/", "/api/teacher-chat", "/api/v1/teacher")
STUDENT_PREFIXES = ("/dashboard", "/chat", "/api/chat/", "/notes", "/doubts", "/profile", "/settings", "/test/", "/api/v1/me",
                    "/api/v1/results", "/api/v1/tests", "/api/v1/notes", "/api/v1/progress", "/api/v1/announcements",
                    "/api/v1/attendance", "/api/v1/ai", "/ai/fullscreen", "/api/notifications", "/api/push/subscribe",
                    "/api/push/unsubscribe", "/api/push/status", "/api/camera/", "/api/student/settings", "/student/chat")


class AuthzIdor(AppCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = sqlite3.connect(cls.db)
        ins = ("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version,username)"
               " VALUES (?,?,?,?,?,?,1,?,0,0,?)")
        pw = generate_password_hash("OtherPass123")
        cls.bob = c.execute(ins, ("Bob", "TEN", "2", "bob@t.local", "2", pw, NOW, "bob_b")).lastrowid
        cls.cara = c.execute(ins, ("Cara", "NINE", "3", "cara@t.local", "3", pw, NOW, "cara_c")).lastrowid
        # Bob's private data
        cls.doubt = c.execute("INSERT INTO doubts (student_id, subject, question, created_at) VALUES (?,?,?,?)",
                              (cls.bob, "Maths", "BOB-PRIVATE-DOUBT", NOW)).lastrowid
        cls.conv = c.execute("INSERT INTO ai_conversations (student_id,title,created_at,updated_at) VALUES (?,?,?,?)",
                             (cls.bob, "bob-private-chat", NOW, NOW)).lastrowid
        c.execute("INSERT INTO ai_messages (conversation_id, role, content, created_at) VALUES (?,?,?,?)",
                  (cls.conv, "user", "BOB-PRIVATE-AI-MESSAGE", NOW))
        low, high = sorted((cls.bob, cls.cara))
        cls.chat = c.execute("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)",
                             (low, high, NOW, NOW)).lastrowid
        cls.msg = c.execute("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at) VALUES (?,?,?,?,?,?)",
                            (cls.chat, cls.bob, "BOB-TO-CARA-SECRET", "u-1", NOW, NOW)).lastrowid
        # Bob's result on a TEN-class test and a NINE-class-only test + note
        cls.test_ten = c.execute("INSERT INTO tests (title,subject,class_name,duration_minutes,created_at,status,is_active) VALUES (?,?,?,?,?,?,1)",
                                 ("Ten test", "Maths", "TEN", 30, NOW, "published")).lastrowid
        cls.test_nine = c.execute("INSERT INTO tests (title,subject,class_name,duration_minutes,created_at,status,is_active) VALUES (?,?,?,?,?,?,1)",
                                  ("Nine test", "Maths", "NINE", 30, NOW, "published")).lastrowid
        cls.result = c.execute("INSERT INTO results (test_id,student_id,score,total_marks,submitted_at) VALUES (?,?,?,?,?)",
                               (cls.test_ten, cls.bob, 7, 10, NOW)).lastrowid
        cls.note_nine = c.execute("INSERT INTO notes (title,subject,class_name,filename,uploaded_at) VALUES (?,?,?,?,?)",
                                  ("Nine notes", "Maths", "NINE", "ffffffffffffffffffffffffffffffff.pdf", NOW)).lastrowid
        c.commit(); c.close()

    def setUp(self):
        c = sqlite3.connect(self.db)
        c.execute("DELETE FROM rate_limit_hits"); c.execute("UPDATE students SET session_version=0")
        c.commit(); c.close()
        from backend.security import throttle
        throttle.reset_cache()

    def as_student(self, sid, name="X", cls_="TEN"):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s.update(student_id=sid, student_name=name, student_class=cls_, sv=0, _csrf_token=CSRF)
        return cl

    # ------------------------------------------------------------------ IDOR
    def test_01_student_cannot_read_or_delete_another_students_doubt(self):
        a = self.student()
        r = a.get("/doubts/%d" % self.doubt)
        self.assertEqual(r.status_code, 404)
        self.assertFalse(b"BOB-PRIVATE-DOUBT" in r.data)
        r = self.post(a, "/doubts/%d/delete" % self.doubt)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.q("SELECT COUNT(*) FROM doubts WHERE id=?", self.doubt)[0][0], 1)
        self.assertEqual(a.get("/api/v1/ai/doubts/%d/messages" % self.doubt).status_code, 404)

    def test_02_student_cannot_touch_another_students_ai_conversation(self):
        a = self.student()
        r = a.get("/api/v1/ai/conversations/%d/messages" % self.conv)
        self.assertEqual(r.status_code, 404)
        self.assertFalse(b"BOB-PRIVATE-AI-MESSAGE" in r.data)
        self.assertEqual(self.post(a, "/api/v1/ai/conversations/%d/delete" % self.conv).status_code, 404)
        self.assertEqual(a.post("/api/v1/ai/conversations/%d/rename" % self.conv, json={"title": "pwned"},
                                headers={"X-CSRFToken": CSRF}).status_code, 404)
        self.assertEqual(a.delete("/api/v1/ai/conversations/%d" % self.conv, headers={"X-CSRFToken": CSRF}).status_code, 404)
        row = self.q("SELECT title, deleted_at FROM ai_conversations WHERE id=?", self.conv)[0]
        self.assertEqual((row[0], row[1]), ("bob-private-chat", None))
        listing = a.get("/api/v1/ai/conversations").get_data(as_text=True)
        self.assertNotIn("bob-private-chat", listing)

    def test_03_student_outside_a_chat_cannot_read_write_or_download_in_it(self):
        a = self.student()                                                   # neither Bob nor Cara
        self.assertEqual(a.get("/chat/%d" % self.chat).status_code, 404)
        for method, url, kw in (("get", "/api/chat/c/%d/messages" % self.chat, {}), ("get", "/api/chat/c/%d/poll" % self.chat, {}),
                                ("post", "/api/chat/c/%d/seen" % self.chat, {"json": {}}),
                                ("post", "/api/chat/c/%d/clear" % self.chat, {"json": {}}),
                                ("get", "/api/chat/messages/%d/history" % self.msg, {}), ("get", "/api/chat/messages/%d/file" % self.msg, {}),
                                ("get", "/api/chat/messages/%d/video" % self.msg, {}),
                                ("post", "/api/chat/messages/%d/delete" % self.msg, {"json": {}}),
                                ("post", "/api/chat/messages/%d/edit" % self.msg, {"json": {"body": "hacked"}}),
                                ("post", "/api/chat/messages/%d/hide" % self.msg, {"json": {}})):
            r = getattr(a, method)(url, headers={"X-CSRFToken": CSRF}, **kw)
            self.assertIn(r.status_code, (400, 403, 404), "%s %s -> %s" % (method, url, r.status_code))
            self.assertFalse(b"BOB-TO-CARA-SECRET" in r.data)
        r = a.post("/api/chat/c/%d/messages" % self.chat, json={"body": "intruder", "uuid": "z-1"}, headers={"X-CSRFToken": CSRF})
        self.assertIn(r.status_code, (400, 403, 404))
        row = self.q("SELECT body, deleted_for_all FROM chat_messages WHERE id=?", self.msg)[0]
        self.assertEqual((row[0], row[1]), ("BOB-TO-CARA-SECRET", 0))
        self.assertEqual(self.q("SELECT COUNT(*) FROM chat_messages WHERE conversation_id=?", self.chat)[0][0], 1)

    def test_04_chat_members_can_still_use_their_own_chat(self):
        cara = self.as_student(self.cara, "Cara", "NINE")
        r = cara.get("/api/chat/c/%d/messages" % self.chat)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(b"BOB-TO-CARA-SECRET" in r.data)

    def test_05_student_cannot_see_another_students_result_or_pdf(self):
        a = self.student()
        r = a.get("/test/%d/result" % self.test_ten)
        self.assertNotEqual(r.status_code, 200)
        r = a.get("/api/v1/results/%d" % self.test_ten)
        self.assertEqual(r.status_code, 404)
        r = a.get("/test/%d/result/pdf" % self.test_ten)
        self.assertNotEqual(r.headers.get("Content-Type"), "application/pdf")
        listing = a.get("/api/v1/results").get_data(as_text=True)
        self.assertNotIn("Ten test", listing)                                  # Bob's result is not in Sam's list
        bob = self.as_student(self.bob, "Bob")
        self.assertEqual(bob.get("/api/v1/results/%d" % self.test_ten).status_code, 200)   # while Bob sees his own

    def test_06_class_separation_for_tests_and_notes(self):
        a = self.student()                                                     # class TEN
        for url in ("/test/%d" % self.test_nine, "/test/%d/exam" % self.test_nine, "/test/%d/leaderboard" % self.test_nine,
                    "/test/%d/confirm" % self.test_nine):
            self.assertEqual(a.get(url).status_code, 404, url)
        for url in ("/test/%d/continue" % self.test_nine, "/test/%d/start" % self.test_nine, "/test/%d/submit" % self.test_nine):
            self.assertEqual(self.post(a, url).status_code, 404, url)
        self.assertEqual(a.get("/notes/download/%d" % self.note_nine).status_code, 404)

    def test_07_parameter_tampering_cannot_change_identity_class_or_role(self):
        a = self.student()
        before = self.q("SELECT name, class_name, is_blocked, is_verified, email, password_hash FROM students WHERE id=?", self.stu)[0]
        bob_before = tuple(self.q("SELECT name, class_name, bio FROM students WHERE id=?", self.bob)[0]) \
            if "bio" in [r[1] for r in self.q("PRAGMA table_info(students)")] else tuple(self.q("SELECT name, class_name FROM students WHERE id=?", self.bob)[0])
        evil = {"student_id": str(self.bob), "id": str(self.bob), "class_name": "NINE", "is_blocked": "1", "is_verified": "0",
                "is_teacher": "1", "email": "evil@t.local", "password_hash": "x", "name": "Hacked", "bio": "hacked", "mobile": "1234567890"}
        for url in ("/profile/edit", "/settings/save/appearance", "/settings/save/account"):
            a.post(url, data=dict(evil, csrf_token=CSRF), headers={"X-CSRFToken": CSRF})
        a.post("/api/student/settings", json=dict(evil, theme="dark"), headers={"X-CSRFToken": CSRF})
        a.patch("/api/student/settings", json=dict(evil, theme="dark"), headers={"X-CSRFToken": CSRF})
        after = self.q("SELECT name, class_name, is_blocked, is_verified, email, password_hash FROM students WHERE id=?", self.stu)[0]
        self.assertEqual(tuple(before), tuple(after))
        bob_after = tuple(self.q("SELECT name, class_name, bio FROM students WHERE id=?", self.bob)[0]) if len(bob_before) == 3 else tuple(self.q("SELECT name, class_name FROM students WHERE id=?", self.bob)[0])
        self.assertEqual(bob_before, bob_after)
        # and the session never became a teacher session
        self.assertEqual(a.get("/api/v1/session").get_json()["data"]["role"], "student")
        self.assertIn(a.get("/teacher/dashboard").status_code, (302, 401, 403))

    def test_08_object_ids_in_odd_forms_never_leak_data(self):
        a = self.student()
        for bad in ("0", "-1", "99999999999999999999", "1e3", "%00", "1%27%20OR%201=1--", "..%2f..%2fetc%2fpasswd", "abc"):
            for base in ("/doubts/", "/chat/", "/test/", "/api/v1/results/", "/api/v1/ai/conversations/", "/notes/download/"):
                r = a.get(base + bad)
                self.assertIn(r.status_code, (400, 404, 405), "%s%s -> %s" % (base, bad, r.status_code))
                self.assertFalse(b"Traceback" in r.data)

    # ------------------------------------------------------------------ student cannot act as teacher
    def test_09_student_cannot_use_teacher_features_even_with_forged_form_fields(self):
        a = self.student()
        n_tests = self.q("SELECT COUNT(*) FROM tests")[0][0]
        r = self.post(a, "/teacher/tests/create", {"title": "student-made", "subject": "x", "class_name": "10", "duration_minutes": "5", "is_teacher": "1"})
        self.assertIn(r.status_code, (302, 401, 403))
        self.assertEqual(self.q("SELECT COUNT(*) FROM tests")[0][0], n_tests)
        self.assertEqual(self.q("SELECT COUNT(*) FROM tests WHERE title='student-made'")[0][0], 0)
        r = self.post(a, "/teacher/students/%d/block" % self.bob)
        self.assertEqual(self.q("SELECT is_blocked FROM students WHERE id=?", self.bob)[0][0], 0)
        r = self.post(a, "/teacher/students/%d/reset-password" % self.bob, {"new_password": "Takeover2026!!", "confirm_password": "Takeover2026!!"})
        self.assertTrue(self.q("SELECT password_hash FROM students WHERE id=?", self.bob)[0][0].startswith(("scrypt", "pbkdf2")))
        for url in ("/teacher/students/export", "/teacher/students", "/teacher/security", "/teacher/audit-log", "/teacher/media", "/teacher/login-activity"):
            r = a.get(url)
            self.assertIn(r.status_code, (302, 401, 403), url)
            self.assertFalse(b"bob@t.local" in r.data)

    def test_10_teacher_view_as_student_is_read_only_and_not_teacher(self):
        t = self.teacher()
        r = self.post(t, "/teacher/students/%d/login-as" % self.stu)
        self.assertEqual(r.status_code, 302)
        with t.session_transaction() as s:
            self.assertTrue(s.get("impersonating"))
            self.assertFalse(s.get("is_teacher"))
            self.assertTrue(s.get("jti"))                                     # a revocable session id of its own
        self.assertIn(t.get("/teacher/dashboard").status_code, (302, 401, 403))
        tok = t.get("/api/v1/csrf").get_json()["data"]["csrf_token"]
        r = t.post("/api/notifications/clear", json={}, headers={"X-CSRFToken": tok})
        self.assertEqual(r.status_code, 403)

    # ------------------------------------------------------------------ signed opaque ids (defence in depth)
    def test_11_opaque_doubt_urls_are_signed_bound_to_purpose_and_never_replace_ownership(self):
        from backend.security import idcodec
        from flask import url_for
        with self.app.test_request_context("/"):
            url = url_for("doubt_view", doubt_id=self.doubt)
        self.assertNotIn(str(self.doubt) + "/", url + "/") if len(str(self.doubt)) > 2 else None
        token = url.rsplit("/", 1)[1]
        self.assertFalse(token.isdigit())
        self.assertEqual(idcodec.decode("doubt", token), self.doubt)
        self.assertIsNone(idcodec.decode("note", token))                     # token made for another kind of object
        tampered = token[:-2] + ("AA" if token[-2:] != "AA" else "BB")
        self.assertIsNone(idcodec.decode("doubt", tampered))
        # Sam (not the owner) holding Bob's perfectly valid token still gets nothing: the ownership check is separate
        a = self.student()
        r = a.get(url)
        self.assertEqual(r.status_code, 404)
        self.assertFalse(b"BOB-PRIVATE-DOUBT" in r.data)
        # the owner can use it
        bob = self.as_student(self.bob, "Bob")
        r = bob.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(b"BOB-PRIVATE-DOUBT" in r.data)
        # a forged token is a plain 404; old numeric links keep working for the owner by default
        self.assertEqual(bob.get("/doubts/" + tampered).status_code, 404)
        self.assertEqual(bob.get("/doubts/%d" % self.doubt).status_code, 200)
        from unittest import mock
        with mock.patch.dict(_os.environ, {"OPAQUE_IDS_ACCEPT_LEGACY": "0"}):
            self.assertEqual(bob.get("/doubts/%d" % self.doubt).status_code, 404)
            self.assertEqual(bob.get(url).status_code, 200)

    # ------------------------------------------------------------------ matrix over every route
    def _paths(self):
        out = []
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint == "static":
                continue
            path = rule.rule.replace("<action>", "accept").replace("<section>", "appearance")
            path = re.sub(r"<(?:[a-z]+(?:\([^)]*\))?:)?[a-z_]+>", "1", path)
            out.append((rule.rule, path, sorted(rule.methods - {"HEAD", "OPTIONS"})))
        return out

    @staticmethod
    def _kwargs(method):
        kw = {"headers": {"X-CSRFToken": CSRF}}
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            kw["json"] = {}
        return kw

    def _calm(self):
        """The abuse monitor (correctly) starts blocking an address after many refused requests; this matrix sends hundreds,
        so it is reset between requests to test the authorisation decision itself."""
        self.x("DELETE FROM rate_limit_hits")
        from backend.security import throttle
        throttle.reset_cache()

    def _refused(self, r):
        loc = r.headers.get("Location", "")
        return r.status_code in (401, 403) or (r.status_code in (301, 302, 303, 307) and "login" in loc)

    def test_20_matrix_anonymous_visitors_are_refused_on_every_protected_route(self):
        n = 0
        for rule, path, methods in self._paths():
            if rule in PUBLIC:
                continue
            for m in methods:
                self._calm()
                cl = self.app.test_client()
                with cl.session_transaction() as s:
                    s["_csrf_token"] = CSRF
                r = getattr(cl, m.lower())(path, **self._kwargs(m))
                self.assertTrue(self._refused(r), "ANONYMOUS %s %s -> %s %s" % (m, path, r.status_code, r.headers.get("Location", "")))
                n += 1
        self.assertGreater(n, 150)

    def test_21_matrix_students_are_refused_on_every_teacher_route(self):
        n = 0
        for rule, path, methods in self._paths():
            if not rule.startswith(TEACHER_PREFIXES) or rule in PUBLIC:
                continue
            for m in methods:
                self._calm()
                self.x("UPDATE students SET session_version=0")
                r = getattr(self.student(), m.lower())(path, **self._kwargs(m))
                self.assertTrue(self._refused(r), "STUDENT %s %s -> %s %s" % (m, path, r.status_code, r.headers.get("Location", "")))
                n += 1
        self.assertGreater(n, 100)

    def test_22_matrix_a_teacher_session_is_refused_on_every_student_only_route(self):
        n = 0
        for rule, path, methods in self._paths():
            if rule in PUBLIC or not rule.startswith(STUDENT_PREFIXES) or rule.startswith(TEACHER_PREFIXES):
                continue
            for m in methods:
                self._calm()
                r = getattr(self.teacher(), m.lower())(path, **self._kwargs(m))
                self.assertTrue(self._refused(r), "TEACHER %s %s -> %s %s" % (m, path, r.status_code, r.headers.get("Location", "")))
                n += 1
        self.assertGreater(n, 50)

    def test_23_every_route_is_classified_no_route_is_forgotten(self):
        """A new route must be added to one of the lists above (public / teacher / student) - otherwise this fails."""
        unknown = [rule for rule, _p, _m in self._paths()
                   if rule not in PUBLIC and not rule.startswith(TEACHER_PREFIXES + STUDENT_PREFIXES)]
        self.assertEqual(unknown, [], "unclassified routes: %s" % unknown)

    def test_24_http_method_abuse_is_not_accepted(self):
        t = self.teacher()
        by_path = {}
        for _rule, path, methods in self._paths():
            by_path.setdefault(path, set()).update(methods)
        checked = 0
        for path, allowed in by_path.items():
            if path.startswith("/teacher/students/") and "delete" in path:
                continue
            for m in ("PUT", "DELETE", "PATCH"):
                if m in allowed:
                    continue
                self._calm()
                r = getattr(t, m.lower())(path, json={}, headers={"X-CSRFToken": CSRF})
                self.assertEqual(r.status_code, 405, "%s %s -> %s" % (m, path, r.status_code))
                checked += 1
        self.assertGreater(checked, 300)
        r = t.open("/teacher/dashboard", method="TRACE")
        self.assertEqual(r.status_code, 405)

    def x(self, sql, *a):
        c = sqlite3.connect(self.db); c.execute(sql, a); c.commit(); c.close()


if __name__ == "__main__":
    unittest.main()

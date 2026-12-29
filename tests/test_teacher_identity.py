# -*- coding: utf-8 -*-
"""Verified teacher identity: defaults, editing, persistence, student view, anti-impersonation."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import io  # noqa: E402
import unittest  # noqa: E402
import uuid  # noqa: E402
from unittest import mock  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200
T, S, PAGE = "/api/teacher-chat", "/api/chat", "/teacher/chat/profile"
H = {"X-CSRFToken": CSRF}


class TeacherIdentity(AppCase):
    def setUp(self):
        self.t, self.s = self.teacher(), self.student()
        self.cid = self.t.post(T + "/start", json={"student_id": self.stu}, headers=H).get_json()["data"]["conversation_id"]
        self.say(self.t, T, "Hello")
        self.save(name="Owner of the App", font="classic", remove_picture="1")
        self.n = 0

    def say(self, cl, api, text):
        r = cl.post("%s/c/%d/messages" % (api, self.cid), json={"uuid": uuid.uuid4().hex[:20], "body": text}, headers=H)
        self.assertIn(r.status_code, (200, 201), r.get_json())
        return r.get_json()["data"]["message"]

    def save(self, cl=None, picture=None, csrf=True, **form):
        data = dict({"accept_terms": "1", "name": "Owner of the App", "font": "classic"}, **form)
        if csrf:
            data["csrf_token"] = CSRF
        if picture:
            data["picture"] = (io.BytesIO(picture[1]), picture[0])
        return (cl or self.t).post(PAGE, data=data, content_type="multipart/form-data")

    def upload_patch(self):
        def fake(filename, data, category=None, limit=None, kinds=None):
            self.n += 1
            self.assertEqual(category, "chat-owner")
            return {"url": "https://res.cloudinary.com/x/image/upload/v1/p%d.png" % self.n, "public_id": "p%d" % self.n}
        return mock.patch("backend.services.image_store.upload", side_effect=fake)

    def peer(self):
        return self.s.get(S + "/chats").get_json()["data"]["chats"][0]["peer"]

    def header(self):
        return self.s.get("%s/c/%d/messages" % (S, self.cid)).get_json()["data"]["peer"]

    def test_default_identity_is_verified(self):
        for p in (self.peer(), self.header()):
            self.assertEqual((p["name"], p["verified"], p["name_font"]), ("Owner of the App", True, "classic"))
            self.assertNotIn("avatar", p)

    def test_change_name_font_and_persist_across_login(self):
        before = self.q("SELECT id, sender_id, conversation_id, body FROM chat_messages ORDER BY id")
        self.assertEqual(self.save(name="  অর্ণব   Sir ", font="signature").status_code, 302)
        for cl_peer in (self.peer(), self.header()):
            self.assertEqual((cl_peer["name"], cl_peer["name_font"], cl_peer["verified"]), ("অর্ণব Sir", "signature", True))
        polled = self.s.get("%s/c/%d/poll?after=0" % (S, self.cid)).get_json()["data"]["peer"]
        self.assertEqual((polled["name"], polled["verified"], polled["avatar"]), ("অর্ণব Sir", True, None))
        self.t, self.s = self.teacher(), self.student()                  # fresh sessions
        self.assertEqual(self.peer()["name"], "অর্ণব Sir")
        self.assertIn('value="অর্ণব Sir"', self.t.get(PAGE).get_data(as_text=True))
        self.assertEqual([tuple(r) for r in before],
                         [tuple(r) for r in self.q("SELECT id, sender_id, conversation_id, body FROM chat_messages ORDER BY id")])
        self.assertEqual(len(self.q("SELECT id FROM students WHERE email='system:teacher-chat'")), 1)

    def test_picture_upload_replace_remove(self):
        with self.upload_patch(), mock.patch("backend.services.image_service.discard_orphan") as gone:
            self.save(picture=("a.png", PNG))
            self.assertIn("p1.png", self.peer()["avatar"])
            self.save(picture=("b.png", PNG))
            self.assertIn("p2.png", self.header()["avatar"])
            self.assertEqual(gone.call_args[0][0], "p1")
            self.save(name="Kept Picture")                                # saving without a file keeps it
            self.assertIn("p2.png", self.peer()["avatar"])
            self.save(remove_picture="1")
            self.assertNotIn("avatar", self.peer())
            self.assertEqual(gone.call_args[0][0], "p2")

    def test_bad_input_changes_nothing(self):
        with self.upload_patch() as up:
            for kw in ({"name": "x"}, {"name": "<b>hi</b>"}, {"name": "Sir \u2714"}, {"name": "a\u202eb"},
                       {"name": "n" * 41}, {"font": "comic; }body{display:none"},
                       {"picture": ("a.png", b"<svg onload=alert(1)>")}, {"picture": ("a.gif", b"GIF89a" + b"0" * 50)},
                       {"picture": ("big.png", PNG + b"0" * (5 * 1024 * 1024))}):
                self.assertEqual(self.save(**dict({"name": "Changed"} if "name" not in kw else {}, **kw)).status_code, 200, kw)
                self.assertEqual(self.peer()["name"], "Owner of the App", kw)
            self.assertFalse(up.called)

    def test_students_and_missing_csrf_cannot_change_it(self):
        self.assertIn(self.save(cl=self.s, name="Hacked").status_code, (302, 403))
        self.assertEqual(self.s.get(PAGE).status_code, 302)
        self.save(name="No Token", csrf=False)
        impersonating = self.teacher()
        with impersonating.session_transaction() as sess:
            sess["impersonating"] = True
        self.save(cl=impersonating, name="While viewing")
        self.assertEqual(self.peer()["name"], "Owner of the App")

    def test_students_cannot_nickname_or_imitate_the_teacher(self):
        r = self.s.post(S + "/nickname/%d" % self.cid, json={"nickname": "Fake"}, headers=H)
        self.assertEqual(r.status_code, 403)
        from backend.services import teacher_identity
        for bad in ("Owner of the App", "owner-of the APP", "Sam \u2705"):
            self.assertIsNotNone(teacher_identity.student_name_error(bad), bad)
        self.assertIsNone(teacher_identity.student_name_error("Riya Das"))
        anon = self.app.test_client()
        with anon.session_transaction() as sess:
            sess["_csrf_token"] = CSRF
        anon.post("/register", data={"accept_terms": "1", "csrf_token": CSRF, "accept_terms": "1", "name": "Owner of the App", "class_name": "TEN",
                                     "email": "fake@t.local", "mobile": "9999999999", "password": "Passw0rd1",
                                     "confirm_password": "Passw0rd1", "verified": "1"})
        self.assertEqual(len(self.q("SELECT id FROM students WHERE email='fake@t.local'")), 0)
        # an existing student with a hand-made tick gets neither the tick nor the badge
        from backend.services import chat_service
        card = chat_service._peer_card({"id": 9, "name": "Sir \u2714", "class_name": "TEN", "is_public": 1})
        self.assertEqual((card["name"], "verified" in card), ("Sir", False))

    def test_messaging_attachment_and_receipts_with_custom_identity(self):
        self.save(name="Maths Owner", font="modern")
        r = self.t.post("%s/c/%d/attachments" % (T, self.cid), content_type="multipart/form-data", headers=H,
                        data={"uuid": uuid.uuid4().hex[:20], "file": (io.BytesIO(b"%PDF-1.4\n" + b"0" * 99), "n.pdf")})
        self.assertIn(r.status_code, (200, 201), r.get_json())
        self.s.post("%s/c/%d/seen" % (S, self.cid), json={}, headers=H)
        msgs = self.t.get("%s/c/%d/messages" % (T, self.cid)).get_json()["data"]["messages"]
        self.assertEqual((msgs[-1]["kind"], msgs[-1]["status"]), ("file", "seen"))
        note = self.q("SELECT title FROM notifications WHERE student_id=? ORDER BY id DESC", self.stu)
        self.assertIn("Maths Owner", note[0]["title"])
        self.say(self.s, S, "Thanks")


if __name__ == "__main__":
    unittest.main()

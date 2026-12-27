# -*- coding: utf-8 -*-
"""Security sweep over everything added in this upgrade: authentication, role checks, CSRF, input validation,
injection attempts, rate limits and data isolation. Every request here is sent WITH a valid CSRF token unless the
test says otherwise, so a refusal can only come from the authentication / authorisation layer."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import io  # noqa: E402
import re  # noqa: E402
import sqlite3  # noqa: E402
import unittest  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

H = {"X-CSRFToken": CSRF}

STUDENT_ROUTES = [  # (method, path, kind) - path uses student id 1 / conv 1 / message 1
    ("POST", "/profile/edit", "form"), ("POST", "/profile/avatar", "form"), ("POST", "/profile/avatar/remove", "form"),
    ("POST", "/settings/save/appearance", "form"), ("POST", "/settings/password", "form"), ("POST", "/settings/logout-everywhere", "form"),
    ("GET", "/api/student/settings", None), ("POST", "/api/student/settings", "json"),
    ("POST", "/api/chat/c/1/attachments", "form"), ("POST", "/api/chat/messages/1/edit", "json"), ("POST", "/api/chat/messages/1/hide", "json"),
    ("GET", "/api/chat/messages/1/history", None), ("GET", "/api/chat/messages/1/file", None),
    ("GET", "/api/v1/ai/conversations?q=x", None), ("POST", "/api/v1/ai/conversations/1/rename", "json"), ("POST", "/api/v1/ai/conversations/1/delete", "json"),
]
TEACHER_ROUTES = [
    ("POST", "/teacher/students/1/profile-permission", "form"), ("POST", "/teacher/students/1/avatar", "form"),
    ("POST", "/teacher/students/1/avatar/remove", "form"), ("POST", "/teacher/students/1/reset-password", "form"),
    ("GET", "/teacher/students/1/edit", None), ("GET", "/teacher/media", None), ("GET", "/teacher/audit-log", None), ("POST", "/teacher/media/retry", "form"),
    ("POST", "/teacher/media/orphans/scan", "form"), ("POST", "/teacher/media/orphans/delete", "form"),
]


def fire(cl, method, path, kind):
    kw = {"headers": H}
    if kind == "json":
        kw["json"] = {"title": "x", "body": "x", "theme": "dark"}
    elif kind == "form":
        kw["data"] = {"csrf_token": CSRF, "new_password": "Whatever2026", "confirm_password": "Whatever2026", "enabled": "0"}
    return getattr(cl, method.lower())(path, **kw)


class SecuritySweep(AppCase):
    def row(self):
        return self.q("SELECT password_hash, profile_edit_enabled, session_version FROM students WHERE id=?", self.stu)[0]

    def test_01_visitors_cannot_reach_any_new_route(self):
        anon = self.app.test_client()
        with anon.session_transaction() as s:
            s["_csrf_token"] = CSRF
        for method, path, kind in STUDENT_ROUTES + TEACHER_ROUTES:
            r = fire(anon, method, path, kind)
            self.assertIn(r.status_code, (301, 302, 401, 403), "%s %s -> %s" % (method, path, r.status_code))

    def test_02_students_cannot_reach_teacher_routes(self):
        before = tuple(self.row())
        cl = self.student()
        for method, path, kind in TEACHER_ROUTES:
            r = fire(cl, method, path, kind)
            self.assertIn(r.status_code, (301, 302, 401, 403), "%s %s -> %s" % (method, path, r.status_code))
        self.assertEqual(tuple(self.row()), before)

    def test_03_teachers_are_not_students(self):
        t = self.teacher()
        for method, path, kind in STUDENT_ROUTES:
            r = fire(t, method, path, kind)
            self.assertIn(r.status_code, (301, 302, 401, 403), "%s %s -> %s" % (method, path, r.status_code))

    def test_04_missing_csrf_token_blocks_every_state_change(self):
        t, s = self.teacher(), self.student()
        before = tuple(self.row())
        for cl, routes in ((t, TEACHER_ROUTES), (s, STUDENT_ROUTES)):
            for method, path, kind in routes:
                if method != "POST":
                    continue
                kw = {"json": {"title": "x"}} if kind == "json" else {"data": {"new_password": "Whatever2026", "confirm_password": "Whatever2026"}}
                r = getattr(cl, "post")(path, **kw)                          # no token anywhere
                self.assertNotIn(r.status_code, (200, 201), "%s accepted a request without CSRF" % path)
        self.assertEqual(tuple(self.row()), before)

    def test_05_student_cannot_forge_another_students_data(self):
        other = self.q("SELECT id FROM students WHERE id<>? LIMIT 1", self.stu)
        c = sqlite3.connect(self.db)
        oid = c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version) "
                        "VALUES ('Victim','TEN','8','v@sec.local','1234567890','HASH',1,'2026-01-01',0,0)").lastrowid
        c.commit(); c.close()
        cl = self.student()
        cl.post("/profile/edit", data={"csrf_token": CSRF, "student_id": oid, "id": oid, "mobile": "9999999999", "bio": "mine"})
        cl.post("/api/student/settings", json={"student_id": oid, "theme": "dark"}, headers=H)
        victim = self.q("SELECT mobile, bio FROM students WHERE id=?", oid)[0]
        self.assertEqual(tuple(victim), ("1234567890", None))
        self.assertEqual(self.q("SELECT COUNT(*) FROM student_settings WHERE student_id=?", oid)[0][0], 0)
        self.assertEqual(self.q("SELECT mobile FROM students WHERE id=?", self.stu)[0][0], "9999999999")
        self.q("SELECT 1")

    def test_06_injection_and_script_payloads_are_inert(self):
        cl = self.student()
        r = cl.get("/api/v1/ai/conversations?q=" + "' OR 1=1 --")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["data"], [])
        cid = self.q("SELECT id FROM ai_conversations WHERE student_id=?", self.stu)
        c = sqlite3.connect(self.db)
        conv = c.execute("INSERT INTO ai_conversations (student_id,title,created_at,updated_at) VALUES (?,?,?,?)", (self.stu, "t", "d", "d")).lastrowid
        c.commit(); c.close()
        payload = "<img src=x onerror=alert(1)>"
        cl.post("/api/v1/ai/conversations/%d/rename" % conv, json={"title": payload}, headers=H)
        self.assertEqual(self.q("SELECT title FROM ai_conversations WHERE id=?", conv)[0][0], payload)     # stored as plain text
        js = open(_os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "static/js/ai-widget.js"), encoding="utf-8").read()
        self.assertNotRegex(js, r"innerHTML\s*=\s*[^;]*\b(title|c\.title)\b")                               # titles are rendered with textContent
        cl.post("/profile/edit", data={"csrf_token": CSRF, "mobile": "9876543210", "bio": "<script>alert(1)</script>"})
        page = cl.get("/profile").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)

    def test_07_no_plain_text_passwords_anywhere(self):
        t, cl = self.teacher(), self.student()
        t.post("/teacher/students/%d/reset-password" % self.stu, data={"csrf_token": CSRF, "new_password": "PlainCheck2026", "confirm_password": "PlainCheck2026"})
        c = sqlite3.connect(self.db)
        for (table,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in c.execute("SELECT * FROM %s" % table):
                self.assertNotIn("PlainCheck2026", " ".join(str(v) for v in row), table)
        h = c.execute("SELECT password_hash FROM students WHERE id=?", (self.stu,)).fetchone()[0]
        self.assertRegex(h, r"^(\$argon2id\$|scrypt:|pbkdf2:)")   # SECURITY UPGRADE: Argon2id added; old formats stay valid
        c.execute("UPDATE students SET session_version=0 WHERE id=?", (self.stu,)); c.commit(); c.close()
        # pages never echo a hash or the reset password
        for url in ("/profile", "/settings"):
            self.assertNotIn("PlainCheck2026", self.student().get(url).get_data(as_text=True))
        self.assertNotIn("password_hash", self.teacher().get("/teacher/students/%d/edit" % self.stu).get_data(as_text=True))

    def test_08_password_change_is_rate_limited(self):
        c = sqlite3.connect(self.db); c.execute("DELETE FROM rate_limit_hits"); c.commit(); c.close()
        cl = self.student()
        before = self.row()["password_hash"]
        for _ in range(9):
            cl.post("/settings/password", data={"csrf_token": CSRF, "current_password": "WrongPassword1", "new_password": "NewPass2026x", "confirm_password": "NewPass2026x"})
        self.assertEqual(self.row()["password_hash"], before)
        r = cl.post("/settings/password", data={"csrf_token": CSRF, "current_password": "StudentPass123", "new_password": "NewPass2026x", "confirm_password": "NewPass2026x"})
        self.assertEqual(self.row()["password_hash"], before, "guessing is throttled: even the right password is refused for a while")
        c = sqlite3.connect(self.db); c.execute("DELETE FROM rate_limit_hits"); c.commit(); c.close()

    def test_09_uploads_are_validated_before_anything_is_stored(self):
        cl = self.student()
        evil = (("shell.php.png", b"<?php system($_GET['c']); ?>"), ("x.png", b"GIF89a" + b"\x00" * 10 + b"<script>"), ("a.svg", b"<svg onload=alert(1)>"))
        for name, data in evil:
            cl.post("/profile/avatar", data={"csrf_token": CSRF, "avatar": (io.BytesIO(data), name)}, content_type="multipart/form-data")
        self.assertIsNone(self.q("SELECT profile_image_url FROM students WHERE id=?", self.stu)[0][0])

    def test_10_downloaded_chat_files_are_never_rendered_inline(self):
        src = open(_os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "backend/routes/web/chat.py"), encoding="utf-8").read()
        self.assertIn("as_attachment=True", src)
        self.assertIn("default-src 'none'; sandbox", src)

    def test_11_no_secret_or_hash_reaches_ai_providers(self):
        from backend.ai import context
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row
        st = c.execute("SELECT * FROM students WHERE id=?", (self.stu,)).fetchone()
        prompt = context.build_system_prompt(c, st, None, query="password secret key token")
        c.close()
        for banned in ("password_hash", "scrypt:", "pbkdf2:", "SECRET_KEY", "CLOUDINARY", "API_KEY", "s@t.local", "session_version"):
            self.assertNotIn(banned, prompt)

    def test_12_cloudinary_secrets_are_not_in_any_page_or_script(self):
        import os
        os.environ["CLOUDINARY_API_SECRET"] = "SENTINEL-SECRET-VALUE-123"
        try:
            for url in ("/dashboard", "/settings", "/profile", "/chat"):
                self.assertNotIn("SENTINEL-SECRET-VALUE-123", self.student().get(url).get_data(as_text=True), url)
            for url in ("/teacher/media", "/teacher/dashboard"):
                self.assertNotIn("SENTINEL-SECRET-VALUE-123", self.teacher().get(url).get_data(as_text=True), url)
        finally:
            os.environ.pop("CLOUDINARY_API_SECRET", None)
        root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        for base in ("static/js", "templates"):
            for dp, _, files in _os.walk(_os.path.join(root, base)):
                for f in files:
                    body = open(_os.path.join(dp, f), encoding="utf-8", errors="ignore").read()
                    # a help text may NAME the setting; a secret VALUE must never be written into a page or script
                    self.assertNotRegex(body, r"""(?i)api_secret\s*[:=]\s*['"][^'"{}\s]+['"]""", f)


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""SECURITY UPGRADE - Layer 6 (files/media), path traversal, Layer 7 (secret exposure), Layer 4 (headers, XSS, redirects,
error pages) and Layer 3 (SQL injection). All tests are executed against a temporary copy of the project."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import io  # noqa: E402
import re  # noqa: E402
import sqlite3  # noqa: E402
import unittest  # noqa: E402
import zipfile  # noqa: E402
from datetime import datetime  # noqa: E402

from werkzeug.security import generate_password_hash  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

NOW = datetime.now().isoformat()
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def docx_bytes():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>"); z.writestr("word/document.xml", "<w/>")
    return b.getvalue()


class FilesAndExposure(AppCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = sqlite3.connect(cls.db)
        cls.bob = c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version,username)"
                            " VALUES ('Bob','TEN','2','bob2@t.local','2',?,1,?,0,0,'bob_files')", (generate_password_hash("x"), NOW)).lastrowid
        low, high = sorted((cls.stu, cls.bob))
        cls.chat = c.execute("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)", (low, high, NOW, NOW)).lastrowid
        c.commit(); c.close()

    def setUp(self):
        c = sqlite3.connect(self.db); c.execute("DELETE FROM rate_limit_hits"); c.execute("UPDATE students SET session_version=0"); c.commit(); c.close()
        from backend.security import throttle
        throttle.reset_cache()

    def send(self, cl, name, data, mime="application/octet-stream", uuid="u-%s"):
        import uuid as _u
        return cl.post("/api/chat/c/%d/attachments" % self.chat, data={"file": (io.BytesIO(data), name, mime), "uuid": _u.uuid4().hex},
                       headers={"X-CSRFToken": CSRF}, content_type="multipart/form-data")

    # ------------------------------------------------------------ uploads (chat)
    def test_01_dangerous_or_disguised_files_are_rejected_in_chat(self):
        a = self.student()
        bad = [("shell.php", b"<?php system($_GET['c']); ?>"), ("run.exe", b"MZ\x90\x00"), ("page.html", b"<script>alert(1)</script>"),
               ("logo.svg", b"<svg onload=alert(1)>"), ("run.sh", b"#!/bin/sh\nrm -rf /"), ("x.pdf", b"<html><script>alert(1)</script></html>"),
               ("x.pdf", b"<script>alert(1)</script> %PDF-1.4"), ("x.docx", b"not a zip"), ("x.png", b"<?php ?>"), ("noext", b"hello"),
               ("shell.php.jpg", b"<?php echo 1; ?>"), ("..\\..\\evil.pdf", b"<html>"), ("a.pdf.exe", PDF)]
        before = self.q("SELECT COUNT(*) FROM chat_messages")[0][0]
        for name, data in bad:
            self.x("DELETE FROM rate_limit_hits")        # the chat has its own upload limiter; this test is about file validation
            r = self.send(a, name, data)
            self.assertIn(r.status_code, (400, 413, 415, 422), "%s -> %s" % (name, r.status_code))
        self.assertEqual(self.q("SELECT COUNT(*) FROM chat_messages")[0][0], before)

    def test_02_good_document_is_stored_under_a_random_name_and_served_as_download_only(self):
        a = self.student()
        r = self.send(a, "../../etc/My Homework (1).pdf", PDF, "application/pdf")
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True)[:200])
        row = self.q("SELECT id, attachment_file, attachment_name FROM chat_messages WHERE attachment_file IS NOT NULL ORDER BY id DESC LIMIT 1")[0]
        self.assertRegex(row["attachment_file"], r"^[0-9a-f]{32}\.pdf$")
        self.assertNotIn("..", row["attachment_name"]); self.assertNotIn("/", row["attachment_name"])
        dl = a.get("/api/chat/messages/%d/file" % row["id"])
        self.assertEqual(dl.status_code, 200)
        self.assertIn("attachment", dl.headers["Content-Disposition"])
        self.assertEqual(dl.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", dl.headers["Cache-Control"])
        self.assertEqual(dl.mimetype, "application/pdf")
        # a student who is not in this chat gets nothing
        c = sqlite3.connect(self.db)
        eve = c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version,username)"
                        " VALUES ('Eve','TEN','9','eve@t.local','9',?,1,?,0,0,'eve_e')", (generate_password_hash("x"), NOW)).lastrowid
        c.commit(); c.close()
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s.update(student_id=eve, student_name="Eve", student_class="TEN", sv=0, _csrf_token=CSRF)
        self.assertEqual(cl.get("/api/chat/messages/%d/file" % row["id"]).status_code, 404)

    def test_03_oversized_chat_file_is_refused(self):
        r = self.send(self.student(), "big.pdf", PDF + b"0" * (11 * 1024 * 1024), "application/pdf")
        self.assertIn(r.status_code, (400, 413))

    def test_04_a_valid_docx_is_accepted_and_a_fake_mime_for_an_image_is_refused(self):
        a = self.student()
        self.assertEqual(self.send(a, "essay.docx", docx_bytes()).status_code, 201)
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        r = self.send(a, "pic.png", png, "text/html")
        self.assertEqual(r.status_code, 400)

    # ------------------------------------------------------------ notes (teacher upload / student download)
    def test_05_teacher_note_upload_accepts_real_pdf_only_and_download_is_class_guarded(self):
        t = self.teacher()
        def up(name, data, cls_="TEN"):
            return t.post("/teacher/notes/upload", data={"title": "Chapter notes", "subject": "Maths", "class_name": cls_,
                          "pdf_file": (io.BytesIO(data), name), "csrf_token": CSRF}, content_type="multipart/form-data")
        n0 = self.q("SELECT COUNT(*) FROM notes")[0][0]
        for name, data in (("a.exe", b"MZ"), ("a.html", b"<html>"), ("a.pdf", b"<html><script>x</script></html>"),
                           ("a.pdf", b"<script>alert(1)</script>\n%PDF-1.4"), ("../../a.php.pdf", b"<?php ?>"), ("a.pdf", b"")):
            up(name, data)
        self.assertEqual(self.q("SELECT COUNT(*) FROM notes")[0][0], n0)
        up("../../good name.pdf", PDF)
        self.assertEqual(self.q("SELECT COUNT(*) FROM notes")[0][0], n0 + 1)
        note = self.q("SELECT id, filename FROM notes ORDER BY id DESC LIMIT 1")[0]
        self.assertRegex(note["filename"], r"^[0-9a-f]{32}\.pdf$")
        a = self.student()
        r = a.get("/notes/download/%d" % note["id"])
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers["Content-Disposition"])
        # same file, but the note belongs to another class -> the student's class cannot download it
        c = sqlite3.connect(self.db); c.execute("UPDATE notes SET class_name='NINE' WHERE id=?", (note["id"],)); c.commit(); c.close()
        self.assertEqual(a.get("/notes/download/%d" % note["id"]).status_code, 404)
        # a hostile stored name can never leave the notes folder
        c = sqlite3.connect(self.db); c.execute("UPDATE notes SET class_name='TEN', filename='../../database.db' WHERE id=?", (note["id"],)); c.commit(); c.close()
        self.assertEqual(a.get("/notes/download/%d" % note["id"]).status_code, 404)

    def test_06_chat_file_helper_refuses_path_tricks(self):
        from backend.services import chat_files
        for bad in ("../x.pdf", "..\\x.pdf", "/etc/passwd", "a/b.pdf", "", None):
            with self.assertRaises(ValueError):
                chat_files.path_of(bad)

    # ------------------------------------------------------------ path traversal and exposed files
    def test_07_private_files_cannot_be_fetched_over_http(self):
        cl = self.app.test_client()
        for url in ("/.env", "/.secret_key", "/database.db", "/database.db-wal", "/app.py", "/backend/config.py", "/requirements.txt",
                    "/.git/config", "/uploads/", "/uploads/notes/", "/logs/security.log", "/backups/", "/tests/appcase.py",
                    "/static/../database.db", "/static/%2e%2e/database.db", "/static/..%2f.env", "/static/..%5c.env",
                    "/static/../../etc/passwd", "/static/%252e%252e/.env", "//etc/passwd", "/static/js/../../.env"):
            r = cl.get(url)
            self.assertIn(r.status_code, (301, 308, 400, 404), "%s -> %s" % (url, r.status_code))
            body = r.get_data(as_text=True)
            self.assertNotIn("SECRET_KEY", body); self.assertNotIn("TEACHER_PASSWORD", body); self.assertNotIn("SQLite format", body)

    def test_08_static_files_and_templates_contain_no_secrets(self):
        import backend.config as cfg
        root = cfg.BASE_DIR
        secret = _os.environ.get("SECRET_KEY") or open(_os.path.join(root, ".secret_key")).read().strip()
        needles = [n for n in (secret, _os.environ.get("TEACHER_PASSWORD"), _os.environ.get("EMAIL_PASSWORD"), _os.environ.get("GEMINI_API_KEY")) if n and len(n) > 5]
        for folder in ("static", "templates"):
            for dp, _d, files in _os.walk(_os.path.join(root, folder)):
                for f in files:
                    if f.endswith((".png", ".jpg", ".ico", ".woff", ".woff2", ".webp", ".gif", ".pdf", ".ttf", ".otf")):
                        continue
                    text = open(_os.path.join(dp, f), encoding="utf-8", errors="ignore").read()
                    for n in needles:
                        self.assertNotIn(n, text, f)
                    self.assertIsNone(re.search(r"AIza[0-9A-Za-z_\-]{30,}|sk-[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY", text), f)

    def test_09_pages_and_apis_never_return_secrets_or_hashes(self):
        for cl, urls in ((self.student(), ("/dashboard", "/profile", "/settings", "/api/v1/me", "/api/student/settings", "/chat")),
                         (self.teacher(), ("/teacher/dashboard", "/teacher/students", "/api/v1/teacher/students", "/teacher/security"))):
            for u in urls:
                body = cl.get(u).get_data(as_text=True)
                for banned in ("password_hash", "$argon2", "scrypt:", "pbkdf2:", _os.environ.get("TEACHER_PASSWORD", "x1y2z3"), "session_version"):
                    self.assertNotIn(banned, body, u)

    # ------------------------------------------------------------ headers / errors / redirects / XSS
    def test_10_security_headers_on_pages_api_and_errors(self):
        cl = self.student()
        for url in ("/dashboard", "/api/v1/me", "/does-not-exist", "/login"):
            r = cl.get(url)
            h = r.headers
            self.assertEqual(h["X-Content-Type-Options"], "nosniff", url)
            self.assertEqual(h["X-Frame-Options"], "SAMEORIGIN", url)
            self.assertEqual(h["Referrer-Policy"], "strict-origin-when-cross-origin", url)
            self.assertIn("frame-ancestors 'self'", h["Content-Security-Policy"], url)
            self.assertIn("object-src 'none'", h["Content-Security-Policy"], url)
            self.assertIn("base-uri 'self'", h["Content-Security-Policy"], url)
            self.assertIn("default-src 'self'", h["Content-Security-Policy"], url)
            self.assertNotIn("script-src 'self' 'unsafe-inline'", h["Content-Security-Policy"], url)
            self.assertNotIn("'unsafe-eval'", h["Content-Security-Policy"], url)
            self.assertIn("no-store", h["Cache-Control"], url)
            self.assertEqual(h["Cross-Origin-Opener-Policy"], "same-origin", url)
            self.assertEqual(h["Cross-Origin-Resource-Policy"], "same-origin", url)
            self.assertIn("camera=()", h["Permissions-Policy"], url)
            self.assertNotIn("Server", [k for k in h.keys() if k == "X-Powered-By"])
        s = cl.get("/static/css/app.css")
        self.assertEqual(s.status_code, 200)
        self.assertEqual(s.headers["X-Content-Type-Options"], "nosniff")

    def test_11_csp_nonce_is_fresh_per_response_and_every_inline_script_carries_it(self):
        a, b = self.anon_get("/login"), self.anon_get("/login")
        na = re.search(r"script-src[^;]*'nonce-([^']+)'", a.headers["Content-Security-Policy"]).group(1)
        nb = re.search(r"script-src[^;]*'nonce-([^']+)'", b.headers["Content-Security-Policy"]).group(1)
        self.assertNotEqual(na, nb)
        html = a.get_data(as_text=True)
        for m in re.finditer(r"<script(?![^>]*\bsrc=)([^>]*)>", html):
            if 'type="application/json"' in m.group(1) or "type='application/json'" in m.group(1):
                pass
            self.assertIn('nonce="%s"' % na, m.group(0))
        self.assertNotRegex(html, r"\son(click|load|error|mouseover)=")

    def anon_get(self, url):
        return self.app.test_client().get(url)

    def test_12_hsts_and_https_redirect_when_forced(self):
        import backend.middleware.security as sec
        from unittest import mock
        with mock.patch.object(sec, "FORCE_HTTPS", True), mock.patch.object(sec, "DEBUG_MODE", False):
            r = self.app.test_client().get("/login", base_url="https://school.example", headers={"X-Forwarded-Proto": "https"})
            self.assertIn("max-age=", r.headers.get("Strict-Transport-Security", ""))
            self.assertIn("upgrade-insecure-requests", r.headers["Content-Security-Policy"])
            r2 = self.app.test_client().get("/login", base_url="http://school.example")
            self.assertEqual(r2.status_code, 301)
            self.assertTrue(r2.headers["Location"].startswith("https://"))

    def test_13_errors_never_show_stack_traces_or_internal_paths(self):
        cl = self.student()
        from backend.core import app
        from unittest import mock

        def _boom(*a, **k):
            raise RuntimeError("secret-internal-detail /home/user/app.py")
        app.config["TESTING"] = False
        try:
            with mock.patch.dict(app.view_functions, {"student_dashboard": _boom}):
                r = cl.get("/dashboard")
            body = r.get_data(as_text=True)
            self.assertEqual(r.status_code, 500)
            for leak in ("Traceback", "RuntimeError", "secret-internal-detail", "/home/user", ".py"):
                self.assertNotIn(leak, body)
            r = cl.get("/api/v1/__nothing")
            self.assertEqual(r.status_code, 404)
            self.assertTrue(r.is_json)
            r = cl.post("/dashboard", headers={"X-CSRFToken": CSRF})
            self.assertEqual(r.status_code, 405)
            self.assertNotIn("Traceback", r.get_data(as_text=True))
        finally:
            app.config["TESTING"] = True

    def test_14_no_open_redirects(self):
        cl = self.app.test_client()
        for url in ("/login?next=https://evil.example", "/login?next=//evil.example", "/teacher/login?next=https://evil.example",
                    "/logout?next=https://evil.example", "/register?next=https://evil.example", "/?next=https://evil.example",
                    "/login?redirect=https://evil.example", "/login?url=//evil.example"):
            r = cl.get(url)
            loc = r.headers.get("Location", "")
            self.assertNotIn("evil.example", loc, url)
        from backend.utils.helpers import safe_next
        with self.app.test_request_context("/"):
            for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)", "\\\\evil.example", "/%0d%0aSet-Cookie:x=1"):
                self.assertNotIn("evil", safe_next(bad) or "")
                self.assertTrue(safe_next(bad).startswith("/"), bad)

    def test_15_stored_xss_payloads_are_escaped_in_pages(self):
        payload = '<script>alert("XSS-1")</script><img src=x onerror=alert(2)>'
        c = sqlite3.connect(self.db)
        c.execute("UPDATE students SET name=? WHERE id=?", (payload, self.bob))
        c.execute("INSERT INTO doubts (student_id, subject, question, created_at) VALUES (?,?,?,?)", (self.stu, "Maths", payload, NOW))
        did = c.execute("SELECT MAX(id) FROM doubts").fetchone()[0]
        c.execute("INSERT INTO announcements (title, content, created_at, is_active) VALUES (?,?,?,1)", (payload, payload, NOW))
        c.commit(); c.close()
        for cl, urls in ((self.student(), ("/dashboard", "/doubts", "/doubts/%d" % did, "/profile")),
                         (self.teacher(), ("/teacher/dashboard", "/teacher/students", "/teacher/doubts", "/teacher/announcements")),
                         (self.app.test_client(), ("/",))):
            for u in urls:
                html = cl.get(u).get_data(as_text=True)
                self.assertNotIn('<script>alert("XSS-1")</script>', html, u)
                self.assertNotIn("<img src=x onerror=alert(2)>", html, u)

    def test_16_reflected_input_is_escaped(self):
        cl = self.student()
        for url in ("/notes?q=%3Cscript%3Ealert(1)%3C/script%3E", "/doubts?q=%3Cscript%3Ealert(1)%3C/script%3E", "/login?x=%22%3E%3Cscript%3E"):
            self.assertNotIn("<script>alert(1)</script>", cl.get(url).get_data(as_text=True), url)

    # ------------------------------------------------------------ SQL injection (dynamic payloads)
    def test_17_sql_injection_payloads_do_not_change_results(self):
        payloads = ["' OR '1'='1", "1; DROP TABLE students;--", "' UNION SELECT password_hash,2,3 FROM students--", "%' OR 1=1 --", "\" OR \"\"=\"",
                    "admin'--", "1' AND (SELECT COUNT(*) FROM students)>0--", "'; ATTACH DATABASE '/tmp/x' AS y;--"]
        students_before = self.q("SELECT COUNT(*) FROM students")[0][0]
        for p in payloads:
            anon = self.app.test_client()
            with anon.session_transaction() as s:
                s["_csrf_token"] = CSRF
            r = anon.post("/login", data={"identifier": p, "password": p, "csrf_token": CSRF})
            self.assertIn("/login", r.headers["Location"])
            self.x("DELETE FROM rate_limit_hits")
            r = anon.post("/teacher/login", data={"username": p, "password": p, "csrf_token": CSRF})
            self.assertIn("/teacher/login", r.headers["Location"])
            self.x("DELETE FROM rate_limit_hits")
            anon.post("/forgot-password", data={"email": p + "@x.io", "csrf_token": CSRF})
            st, te = self.student(), self.teacher()
            for cl, base in ((st, ("/notes?q=", "/doubts?q=", "/api/v1/tests?q=", "/api/v1/notes?q=", "/api/v1/ai/conversations?q=", "/chat?q=")),
                             (te, ("/teacher/students?q=", "/teacher/students?search=", "/teacher/login-activity?q=", "/teacher/doubts?q=",
                                   "/teacher/audit-log?student=", "/api/v1/teacher/students?q=", "/teacher/activity?q=", "/teacher/tests?q="))):
                for b in base:
                    r = cl.get(b + __import__("urllib.parse", fromlist=["x"]).quote(p))
                    self.assertLess(r.status_code, 500, "%s%s -> %s" % (b, p, r.status_code))
                    body = r.get_data(as_text=True)                  # the payload text itself may be echoed (escaped); stored hashes must not appear
                    self.assertNotIn("scrypt:", body); self.assertNotIn("$argon2", body); self.assertNotIn("pbkdf2:", body)
            self.x("DELETE FROM rate_limit_hits")
            from backend.security import throttle
            throttle.reset_cache()
        self.assertEqual(self.q("SELECT COUNT(*) FROM students")[0][0], students_before)
        self.assertEqual(self.q("SELECT name FROM sqlite_master WHERE name='students'")[0][0], "students")

    def test_18_every_dynamic_sql_statement_in_the_code_base_is_reviewed(self):
        """Static scan: any execute() whose SQL is NOT a plain string literal must be on the reviewed list
        (tests/security_sql_review.json). A NEW dynamic statement fails here until a human has checked it."""
        import ast, json
        root = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "backend")
        reviewed = json.load(open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "security_sql_review.json")))
        found = {}
        for dp, _d, files in _os.walk(root):
            for f in files:
                if not f.endswith(".py"):
                    continue
                path = _os.path.join(dp, f)
                tree = ast.parse(open(path, encoding="utf-8").read())
                rel = _os.path.relpath(path, root).replace("\\", "/")
                for fn in ast.walk(tree):
                    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    for node in ast.walk(fn):
                        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("execute", "executemany", "executescript") and node.args:
                            arg = node.args[0]
                            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                                continue
                            if isinstance(arg, ast.BinOp) and isinstance(arg.left, ast.Constant) and False:
                                continue
                            found.setdefault("%s::%s" % (rel, fn.name), 0)
                            found["%s::%s" % (rel, fn.name)] += 1
        new = sorted(k for k in found if k not in reviewed)
        self.assertEqual(new, [], "unreviewed dynamic SQL: %s (review it, then add it to tests/security_sql_review.json)" % new)

    def x(self, sql, *a):
        c = sqlite3.connect(self.db); c.execute(sql, a); c.commit(); c.close()


if __name__ == "__main__":
    unittest.main()

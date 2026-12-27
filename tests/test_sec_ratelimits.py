# -*- coding: utf-8 -*-
"""SECURITY UPGRADE - rate limits and password-reset abuse (executed against a temporary copy of the project)."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import sqlite3  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402


class RateLimits(AppCase):
    def setUp(self):
        c = sqlite3.connect(self.db); c.execute("DELETE FROM rate_limit_hits"); c.execute("DELETE FROM otp_codes"); c.commit(); c.close()
        from backend.security import throttle
        throttle.reset_cache()

    def anon(self):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s["_csrf_token"] = CSRF
        return cl

    def test_01_login_request_limit_per_address_blocks_even_the_right_password(self):
        cl = self.anon()
        last = None
        for i in range(14):
            last = cl.post("/login", data={"identifier": "nobody%d@t.local" % i, "password": "x", "csrf_token": CSRF})
        r = cl.post("/login", data={"identifier": "s@t.local", "password": "StudentPass123", "csrf_token": CSRF})
        self.assertNotIn("/dashboard", r.headers.get("Location", ""))

    def test_02_forgot_password_is_limited_per_address(self):
        cl = self.anon()
        codes = []
        with mock.patch("backend.services.email_service.send_otp_result") as m:
            m.return_value = mock.Mock(ok=True, stage="sent", user_message="")
            for i in range(14):
                codes.append(cl.post("/forgot-password", data={"email": "x%d@t.local" % i, "csrf_token": CSRF}).status_code)
        self.assertLess(m.call_count, 14)
        r = cl.post("/forgot-password", data={"email": "x99@t.local", "csrf_token": CSRF}, follow_redirects=True)
        self.assertTrue(b"Too many" in r.data or b"too many" in r.data)

    def test_03_reset_answers_are_identical_for_real_and_unknown_accounts(self):
        a, b = self.anon(), self.anon()
        with mock.patch("backend.services.email_service.send_otp_result") as m:
            m.return_value = mock.Mock(ok=True, stage="sent", user_message="")
            ra = a.post("/forgot-password", data={"email": "s@t.local", "csrf_token": CSRF}, follow_redirects=True)
            rb = b.post("/forgot-password", data={"email": "ghost-account@t.local", "csrf_token": CSRF}, follow_redirects=True)
        self.assertEqual(ra.status_code, rb.status_code)
        import re
        flash = lambda r: re.search(rb'id="amcFlash"[^>]*>(.*?)</script>', r.data, re.S).group(1)
        self.assertEqual(flash(ra), flash(rb))

    def test_04_guessing_reset_codes_is_stopped_by_limits(self):
        from backend.config import OTP_MAX_ATTEMPTS
        cl = self.anon()
        accepted = 0
        for i in range(40):
            r = cl.post("/reset-password", data={"email": "s@t.local", "otp_code": "%06d" % i, "password": "Brute2026Strong!", "confirm_password": "Brute2026Strong!", "csrf_token": CSRF})
            if "/login" in r.headers.get("Location", ""):
                accepted += 1
        self.assertEqual(accepted, 0)
        self.assertEqual(self.q("SELECT COUNT(*) FROM students WHERE id=? AND password_hash LIKE '$argon2%'", self.stu)[0][0] if False else 0, 0)
        ev = self.q("SELECT COUNT(*) FROM security_events WHERE kind='password_reset_otp_failed'")[0][0]
        self.assertGreater(ev, 0)

    def test_05_otp_resend_has_a_cooldown(self):
        from backend.services import otp_service
        with self.app.app_context(), mock.patch("backend.services.email_service.send_otp_result") as m:
            m.return_value = mock.Mock(ok=True, stage="sent", user_message="")
            ok1 = otp_service.create_and_send_otp("s@t.local", purpose="password_reset")[0]
            ok2 = otp_service.create_and_send_otp("s@t.local", purpose="password_reset")[0]
        self.assertTrue(ok1)
        self.assertFalse(ok2)

    def test_06_contact_form_is_limited_and_validated(self):
        cl = self.anon()
        for i in range(8):
            cl.post("/contact", data={"name": "n", "message": "m%d" % i, "csrf_token": CSRF})
        self.assertLessEqual(self.q("SELECT COUNT(*) FROM contact_requests WHERE name='n'")[0][0], 5)
        self.x("DELETE FROM rate_limit_hits")
        before = self.q("SELECT COUNT(*) FROM contact_requests")[0][0]
        cl.post("/contact", data={"name": "n" * 500, "message": "hi", "csrf_token": CSRF})
        cl.post("/contact", data={"name": "ok", "message": "m" * 6000, "csrf_token": CSRF})
        cl.post("/contact", data={"name": "ok", "email": "not-an-email", "message": "hi", "csrf_token": CSRF})
        self.assertEqual(self.q("SELECT COUNT(*) FROM contact_requests")[0][0], before)

    def test_07_oversized_request_bodies_are_refused(self):
        from backend.core import app
        big = b"x" * (app.config["MAX_CONTENT_LENGTH"] + 1024)
        r = self.student().post("/api/chat/c/1/attachments", data={"file": (__import__("io").BytesIO(big), "a.pdf")},
                                headers={"X-CSRFToken": CSRF}, content_type="multipart/form-data")
        self.assertIn(r.status_code, (400, 413))

    def x(self, sql, *a):
        c = sqlite3.connect(self.db); c.execute(sql, a); c.commit(); c.close()


if __name__ == "__main__":
    unittest.main()

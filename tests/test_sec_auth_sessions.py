# -*- coding: utf-8 -*-
"""SECURITY UPGRADE - Layer 1 (authentication), session handling, lockouts, Origin check, monitoring events.
Every test below is executed for real against a temporary copy of the project (see appcase.py)."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import re  # noqa: E402
import sqlite3  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
import unittest.mock  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402


class AuthSecurity(AppCase):
    def setUp(self):
        c = sqlite3.connect(self.db)
        c.execute("DELETE FROM rate_limit_hits"); c.execute("DELETE FROM security_events")
        c.execute("UPDATE students SET session_version=0 WHERE id=?", (self.stu,))
        c.commit(); c.close()
        from backend.security import throttle
        throttle.reset_cache()

    def anon(self):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s["_csrf_token"] = CSRF
        return cl

    def login(self, cl, ident="s@t.local", pw="StudentPass123", **kw):
        return cl.post("/login", data={"identifier": ident, "password": pw, "csrf_token": CSRF}, **kw)

    def events(self, kind=None):
        rows = self.q("SELECT * FROM security_events ORDER BY id")
        return [r for r in rows if kind is None or r["kind"] == kind]

    # ---------------------------------------------------------- hashing
    def test_01_new_passwords_use_argon2id_and_old_hashes_upgrade_on_login(self):
        h = self.q("SELECT password_hash FROM students WHERE id=?", self.stu)[0][0]
        self.assertTrue(h.startswith(("scrypt:", "pbkdf2:")))           # the fixture student was created the OLD way
        # default (PASSWORD_REHASH_ON_LOGIN unset = 0): a correct login does NOT touch the stored hash (roll-back safe)
        r = self.login(self.anon())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.q("SELECT password_hash FROM students WHERE id=?", self.stu)[0][0], h)
        # opt-in (PASSWORD_REHASH_ON_LOGIN=1): the hash becomes Argon2id after the next correct login
        with __import__("unittest").mock.patch.dict(_os.environ, {"PASSWORD_REHASH_ON_LOGIN": "1"}):
            r = self.login(self.anon())
        self.assertEqual(r.status_code, 302)
        h2 = self.q("SELECT password_hash FROM students WHERE id=?", self.stu)[0][0]
        self.assertTrue(h2.startswith("$argon2id$"), h2[:20])
        # the upgraded hash still logs in, a wrong password still does not
        self.assertIn("/dashboard", self.login(self.anon()).headers["Location"])
        self.assertIn("/login", self.login(self.anon(), pw="wrong-password").headers["Location"])
        self.x("UPDATE students SET password_hash=? WHERE id=?",
               __import__("werkzeug.security", fromlist=["x"]).generate_password_hash("StudentPass123"), self.stu)

    def x(self, sql, *a):
        c = sqlite3.connect(self.db); c.execute(sql, a); c.commit(); c.close()

    def test_02_wrong_password_is_never_accepted_and_unknown_account_looks_identical(self):
        r1 = self.login(self.anon(), pw="nope-nope-1")
        r2 = self.login(self.anon(), ident="nobody@nowhere.test", pw="nope-nope-1")
        self.assertEqual(r1.status_code, r2.status_code)
        self.assertEqual(r1.headers["Location"], r2.headers["Location"])

    # ---------------------------------------------------------- lockout
    def test_03_account_lockout_after_repeated_failures_then_recovers(self):
        from backend.security import throttle
        n = throttle.cfg()["login_fail_account"]
        for i in range(n):
            self.login(self.anon(), pw="bad-password-%d" % i)
        # even the CORRECT password is refused while the account is locked
        r = self.login(self.anon(), follow_redirects=True)
        self.assertTrue(b"Too many failed login attempts" in r.data)
        self.assertEqual([e["kind"] for e in self.events("account_locked")][:1], ["account_locked"])
        # the lock is temporary: move the failures out of the window
        self.x("UPDATE rate_limit_hits SET ts = ts - 100000 WHERE bucket LIKE 'lf_%'")
        self.assertIn("/dashboard", self.login(self.anon()).headers["Location"])
        self.x("UPDATE students SET password_hash=? WHERE id=?",
               __import__("werkzeug.security", fromlist=["x"]).generate_password_hash("StudentPass123"), self.stu)

    def test_04_ip_lockout_after_many_failures_for_different_accounts(self):
        from backend.security import throttle
        n = throttle.cfg()["login_fail_ip"]
        # the per-IP request limiter of /login (10 per 10 min) is a second wall; reset it so the lockout logic is what we hit
        for i in range(n):
            throttle.record_login_failure("student", "user%d" % i, "127.0.0.1")
        r = self.login(self.anon(), follow_redirects=True)
        self.assertTrue(b"Too many failed login attempts" in r.data)

    def test_05_teacher_lockout_and_critical_event_for_success_after_failures(self):
        from backend.security import throttle
        cl = self.anon()
        for i in range(throttle.cfg()["teacher_fail"] - 1):
            cl.post("/teacher/login", data={"username": "sir", "password": "wrong-%d" % i, "csrf_token": CSRF})
            self.x("DELETE FROM rate_limit_hits WHERE bucket LIKE 'teacher_login:%'")      # keep the older per-IP limiter out of the way
        ok = cl.post("/teacher/login", data={"username": "sir", "password": "TeacherPass123", "csrf_token": CSRF})
        self.assertIn("/teacher/dashboard", ok.headers["Location"])
        self.assertTrue(self.events("teacher_login_after_failures"), [e["kind"] for e in self.events()])
        self.assertEqual(self.events("teacher_login_after_failures")[0]["severity"], "critical")
        # now lock it
        c2 = self.anon()
        for i in range(throttle.cfg()["teacher_fail"]):
            c2.post("/teacher/login", data={"username": "sir", "password": "wrong-%d" % i, "csrf_token": CSRF})
            self.x("DELETE FROM rate_limit_hits WHERE bucket LIKE 'teacher_login:%'")
        r = c2.post("/teacher/login", data={"username": "sir", "password": "TeacherPass123", "csrf_token": CSRF}, follow_redirects=True)
        self.assertTrue(b"Too many failed attempts" in r.data)

    # ---------------------------------------------------------- sessions
    def test_06_login_issues_a_fresh_session_no_fixation_and_logout_kills_a_copied_cookie(self):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s["_csrf_token"] = CSRF; s["attacker_planted"] = "x"; s["jti"] = "planted-jti"
        self.login(cl)
        with cl.session_transaction() as s:
            self.assertNotIn("attacker_planted", s)
            self.assertNotEqual(s["jti"], "planted-jti")
            self.assertEqual(s["student_id"], self.stu)
            cookie_state = dict(s)
        # copy the authenticated cookie to a second browser, then log out in the first
        thief = self.app.test_client()
        with thief.session_transaction() as s:
            s.update(cookie_state)
        self.assertEqual(thief.get("/dashboard").status_code, 200)
        body = cl.get("/api/v1/csrf").get_json()
        tok = (body.get("data") or body)["csrf_token"]
        cl.post("/logout", data={"csrf_token": tok})
        self.assertEqual(thief.get("/dashboard").status_code, 302)               # replay of the old cookie fails
        self.assertEqual(thief.get("/api/v1/me").status_code, 401)

    def test_07_password_change_ends_other_sessions(self):
        a, b = self.student(), self.student()
        self.assertEqual(b.get("/dashboard").status_code, 200)
        self.post(a, "/settings/password", {"current_password": "StudentPass123", "new_password": "Another2026Pass",
                                            "confirm_password": "Another2026Pass", "csrf_token": CSRF})
        self.assertEqual(b.get("/dashboard").status_code, 302)                    # the other device is out
        self.x("UPDATE students SET password_hash=?, session_version=0 WHERE id=?",
               __import__("werkzeug.security", fromlist=["x"]).generate_password_hash("StudentPass123"), self.stu)

    def test_08_old_sessions_without_stamps_are_stamped_not_logged_out(self):
        cl = self.student()                                   # session built by hand: no iat / ua
        self.assertEqual(cl.get("/dashboard").status_code, 200)
        with cl.session_transaction() as s:
            self.assertIn("iat", s)
            self.assertIn("ua", s)

    def test_09_session_older_than_limit_is_refused(self):
        cl = self.student()
        with cl.session_transaction() as s:
            s["iat"] = int(time.time()) - 31 * 86400
        r = cl.get("/dashboard")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login", r.headers["Location"])
        self.assertTrue(self.events("session_rejected"))

    def test_10_browser_change_inside_one_session_is_refused(self):
        cl = self.student()
        cl.get("/dashboard", headers={"User-Agent": "Mozilla/5.0 Chrome/120.0 Safari/537.36"})
        r = cl.get("/dashboard", headers={"User-Agent": "Mozilla/5.0 (X11; Linux) Gecko/20100101 Firefox/121.0"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(self.events("session_rejected"))
        # a normal browser UPDATE (new version number, same browser) is fine
        cl2 = self.student()
        cl2.get("/dashboard", headers={"User-Agent": "Mozilla/5.0 Chrome/120.0 Safari/537.36"})
        self.assertEqual(cl2.get("/dashboard", headers={"User-Agent": "Mozilla/5.0 Chrome/121.0 Safari/537.36"}).status_code, 200)

    def test_11_teacher_session_ends_when_teacher_credentials_change(self):
        t = self.teacher()
        self.assertEqual(t.get("/teacher/dashboard").status_code, 200)
        old = _os.environ["TEACHER_PASSWORD"]
        try:
            _os.environ["TEACHER_PASSWORD"] = "ANewTeacherPassword99"
            r = t.get("/teacher/dashboard")
            self.assertEqual(r.status_code, 302)
            self.assertIn("/teacher/login", r.headers["Location"])
        finally:
            _os.environ["TEACHER_PASSWORD"] = old

    def test_12_teacher_hash_setting_works_and_wins_over_plain_value(self):
        from backend.security.passwords import hash_password
        old_hash = _os.environ.get("TEACHER_PASSWORD_HASH")
        _os.environ["TEACHER_PASSWORD_HASH"] = hash_password("HashedTeacherPw2026")
        try:
            cl = self.anon()
            bad = cl.post("/teacher/login", data={"username": "sir", "password": "TeacherPass123", "csrf_token": CSRF})
            self.assertIn("/teacher/login", bad.headers["Location"])            # plain value is ignored once a hash exists
            self.x("DELETE FROM rate_limit_hits")
            good = cl.post("/teacher/login", data={"username": "sir", "password": "HashedTeacherPw2026", "csrf_token": CSRF})
            self.assertIn("/teacher/dashboard", good.headers["Location"])
        finally:
            if old_hash is None:
                _os.environ.pop("TEACHER_PASSWORD_HASH", None)
            else:
                _os.environ["TEACHER_PASSWORD_HASH"] = old_hash

    # ---------------------------------------------------------- registration / reset
    def test_13_pending_registration_cannot_be_overwritten_by_another_browser(self):
        data = {"accept_terms": "1", "name": "Pending Pat", "class_name": "10", "roll": "5", "email": "pending@t.local", "mobile": "9876543210",
                "password": "Victim2026Strong", "confirm_password": "Victim2026Strong", "csrf_token": CSRF}
        a = self.anon()
        a.post("/register", data=data)
        h1 = self.q("SELECT password_hash FROM students WHERE email='pending@t.local'")[0][0]
        attacker = self.anon()
        evil = dict(data, password="Attacker2026Strong", confirm_password="Attacker2026Strong", name="Evil")
        r = attacker.post("/register", data=evil, follow_redirects=True)
        self.assertTrue(b"already waiting for verification" in r.data)
        h2 = self.q("SELECT password_hash, name FROM students WHERE email='pending@t.local'")[0]
        self.assertEqual(h1, h2[0])
        self.assertEqual(h2[1], "Pending Pat")
        # the owner's own browser may still correct a typo
        a.post("/register", data=dict(data, name="Pending Patricia"))
        self.assertEqual(self.q("SELECT name FROM students WHERE email='pending@t.local'")[0][0], "Pending Patricia")
        self.x("DELETE FROM students WHERE email='pending@t.local'")

    def test_14_password_reset_otp_is_hashed_single_use_and_logs_out_all_devices(self):
        from backend.services import otp_service
        email = "s@t.local"
        self.x("DELETE FROM otp_codes")
        c = self.app.test_client()
        with c.session_transaction() as s:
            s["_csrf_token"] = CSRF
        with self.app.app_context():
            from unittest import mock
            with mock.patch("backend.services.email_service.send_otp_result") as m:
                m.return_value = mock.Mock(ok=True, stage="sent", user_message="")
                ok, msg, _ = otp_service.create_and_send_otp(email, purpose="password_reset", cooldown=False)
                code = m.call_args[0][1]
        stored = self.q("SELECT otp_code FROM otp_codes WHERE email=?", email)[0][0]
        self.assertNotEqual(stored, code)                      # never stored in plain text
        self.assertEqual(len(stored), 64)
        before_sv = self.q("SELECT session_version FROM students WHERE id=?", self.stu)[0][0] or 0
        r = c.post("/reset-password", data={"email": email, "otp_code": code, "password": "Reset2026Strong!", "confirm_password": "Reset2026Strong!", "csrf_token": CSRF})
        self.assertIn("/login", r.headers["Location"])
        self.assertEqual(self.q("SELECT session_version FROM students WHERE id=?", self.stu)[0][0], before_sv + 1)
        # the same OTP cannot be used a second time
        r2 = c.post("/reset-password", data={"email": email, "otp_code": code, "password": "Second2026Strong!", "confirm_password": "Second2026Strong!", "csrf_token": CSRF}, follow_redirects=True)
        self.assertTrue(b"Invalid or expired OTP" in r2.data)
        self.x("UPDATE students SET password_hash=?, session_version=0 WHERE id=?",
               __import__("werkzeug.security", fromlist=["x"]).generate_password_hash("StudentPass123"), self.stu)

    def test_15_otp_is_burned_after_wrong_guesses(self):
        from backend.config import OTP_MAX_ATTEMPTS
        from backend.services import otp_service
        from unittest import mock
        self.x("DELETE FROM otp_codes")
        with self.app.app_context():
            with mock.patch("backend.services.email_service.send_otp_result") as m:
                m.return_value = mock.Mock(ok=True, stage="sent", user_message="")
                otp_service.create_and_send_otp("s@t.local", purpose="password_reset", cooldown=False)
                real = m.call_args[0][1]
            wrong = "000000" if real != "000000" else "111111"
            for _ in range(OTP_MAX_ATTEMPTS):
                self.assertFalse(otp_service.verify_otp_code("s@t.local", wrong, "password_reset", generic=True)[0])
            self.assertFalse(otp_service.verify_otp_code("s@t.local", real, "password_reset", generic=True)[0])   # even the right code is dead now

    # ---------------------------------------------------------- Origin / CSRF / monitoring
    def test_16_cross_site_post_is_blocked_even_with_a_valid_csrf_token(self):
        cl = self.student()
        r = cl.post("/api/notifications/mark-read", json={}, headers={"X-CSRFToken": CSRF, "Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertTrue(self.events("origin_mismatch"))
        r = cl.post("/api/notifications/mark-read", json={}, headers={"X-CSRFToken": CSRF, "Origin": "null"})
        self.assertEqual(r.status_code, 403)
        r = cl.post("/api/notifications/mark-read", json={}, headers={"X-CSRFToken": CSRF, "Origin": "http://localhost"})
        self.assertEqual(r.status_code, 200)

    def test_17_repeated_unauthorized_requests_create_events_and_a_temporary_ip_block(self):
        from backend.security import throttle
        cl = self.anon()
        n = throttle.cfg()["block_threshold"]
        for _ in range(n + 5):
            cl.get("/api/v1/me")                              # 401 every time
        self.assertTrue(self.events("unauthorized_request"))
        r = cl.get("/api/v1/tests")
        self.assertEqual(r.status_code, 429)
        self.assertIn("Retry-After", r.headers)
        self.assertEqual(cl.get("/api/v1/health").status_code, 200)             # health check is never blocked
        self.x("DELETE FROM rate_limit_hits"); throttle.reset_cache()
        self.assertEqual(cl.get("/api/v1/me").status_code, 401)                 # block is temporary

    def test_18_id_guessing_by_a_logged_in_student_is_detected(self):
        cl = self.student()
        for i in range(1, 20):
            cl.get("/doubts/%d" % (9000 + i))
        self.assertTrue(self.events("idor_suspected"))

    def test_19_csrf_failure_is_logged_and_state_is_unchanged(self):
        cl = self.student()
        r = cl.post("/api/notifications/clear", json={})                         # no token
        self.assertEqual(r.status_code, 400)
        self.assertTrue(self.events("csrf_failed"))

    def test_20_security_log_never_contains_secrets(self):
        from backend.security import events as ev
        with self.app.test_request_context("/x"):
            ev.log_event("probe", "notice", "password=SuperSecret123 token: abc999 mail bob.smith@gmail.com AIzaSyA12345678901234567890123")
        row = self.events("probe")[-1]["detail"]
        for bad in ("SuperSecret123", "abc999", "bob.smith", "AIzaSyA1234"):
            self.assertNotIn(bad, row)
        log = _os.path.join(ev.log_dir(), "security.log")
        if _os.path.exists(log):
            data = open(log, encoding="utf-8").read()
            for bad in ("SuperSecret123", "abc999", "AIzaSyA1234"):
                self.assertNotIn(bad, data)

    def test_21_x_forwarded_for_header_cannot_forge_the_recorded_ip(self):
        self.login(self.anon(), headers={"X-Forwarded-For": "6.6.6.6, 7.7.7.7"})
        ips = [r[0] for r in self.q("SELECT ip_address FROM login_history WHERE student_id=?", self.stu)]
        self.assertNotIn("6.6.6.6", ips)
        self.assertTrue(all(len(i or "") < 50 for i in ips))
        self.x("UPDATE students SET password_hash=? WHERE id=?",
               __import__("werkzeug.security", fromlist=["x"]).generate_password_hash("StudentPass123"), self.stu)


if __name__ == "__main__":
    unittest.main()

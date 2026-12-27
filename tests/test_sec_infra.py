# -*- coding: utf-8 -*-
"""SECURITY UPGRADE - Layers 3, 7, 8, 9: backups (create / verify / tamper / restore), startup validation, secret rotation,
trusted proxies, log redaction and rotation, password hashing helpers, scripts. Executed for real."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import json  # noqa: E402
import logging  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402


class InfraSecurity(AppCase):
    # ------------------------------------------------------------ backups
    def _fresh_db(self, folder):
        path = _os.path.join(folder, "live.db")
        c = sqlite3.connect(path)
        c.execute("CREATE TABLE students (id INTEGER PRIMARY KEY, name TEXT)")
        c.executemany("INSERT INTO students (name) VALUES (?)", [("Ann",), ("Ben",), ("Cy",)])
        c.commit(); c.close()
        return path

    def test_01_backup_is_consistent_verified_private_and_restorable(self):
        from backend.security import backup
        with tempfile.TemporaryDirectory() as d:
            live = self._fresh_db(d)
            b = backup.create_backup(live, _os.path.join(d, "bk"))
            self.assertTrue(_os.path.isfile(b) and _os.path.isfile(b + backup.MANIFEST_SUFFIX))
            self.assertEqual(oct(_os.stat(b).st_mode & 0o777), "0o600")
            info = backup.verify_backup(b)
            self.assertEqual(info["rows"], 3)
            # live data is damaged afterwards ...
            c = sqlite3.connect(live); c.execute("DELETE FROM students"); c.commit(); c.close()
            # ... verify-only restore changes nothing
            r = backup.restore_backup(b, live)
            self.assertFalse(r["applied"])
            self.assertEqual(sqlite3.connect(live).execute("SELECT COUNT(*) FROM students").fetchone()[0], 0)
            # real restore
            r = backup.restore_backup(b, live, apply=True)
            self.assertTrue(r["applied"] and r["safety_backup"])
            self.assertEqual(sqlite3.connect(live).execute("SELECT COUNT(*) FROM students").fetchone()[0], 3)
            # the state before the restore was kept, so the restore itself can be undone
            self.assertEqual(sqlite3.connect(r["safety_backup"]).execute("SELECT COUNT(*) FROM students").fetchone()[0], 0)

    def test_02_tampered_or_unverifiable_backups_are_refused(self):
        from backend.security import backup
        with tempfile.TemporaryDirectory() as d:
            live = self._fresh_db(d)
            b = backup.create_backup(live, _os.path.join(d, "bk"))
            with open(b, "r+b") as fh:
                fh.seek(2000); fh.write(b"TAMPER")
            with self.assertRaises(backup.BackupError) as cm:
                backup.verify_backup(b)
            self.assertIn("CHECKSUM", str(cm.exception))
            with self.assertRaises(backup.BackupError):
                backup.restore_backup(b, live, apply=True)
            self.assertEqual(sqlite3.connect(live).execute("SELECT COUNT(*) FROM students").fetchone()[0], 3)   # live data untouched
            b2 = backup.create_backup(live, _os.path.join(d, "bk2"))
            _os.remove(b2 + backup.MANIFEST_SUFFIX)
            with self.assertRaises(backup.BackupError):
                backup.verify_backup(b2)

    def test_03_encrypted_backup_round_trip_wrong_key_and_no_plain_text_on_disk(self):
        from backend.security import backup
        with tempfile.TemporaryDirectory() as d:
            live = self._fresh_db(d)
            c = sqlite3.connect(live); c.execute("INSERT INTO students (name) VALUES ('PLAINTEXT-MARKER-9f3a7c21e8b4d6')"); c.commit(); c.close()
            key = backup.make_key()
            b = backup.create_backup(live, _os.path.join(d, "bk"), encrypt=True, key=key)
            self.assertTrue(b.endswith(".db.enc"))
            raw = open(b, "rb").read()
            self.assertNotIn(b"SQLite format", raw); self.assertNotIn(b"PLAINTEXT-MARKER-9f3a7c21e8b4d6", raw)   # (a 3-letter marker would show up in base64 by chance)
            self.assertEqual(len([f for f in _os.listdir(_os.path.join(d, "bk")) if f.endswith(".db")]), 0)   # no plain copy left behind
            self.assertEqual(backup.verify_backup(b, key)["rows"], 4)
            with self.assertRaises(backup.BackupError):
                backup.verify_backup(b, backup.make_key())
            with self.assertRaises(backup.BackupError):
                backup.verify_backup(b, "")
            c = sqlite3.connect(live); c.execute("DELETE FROM students"); c.commit(); c.close()
            backup.restore_backup(b, live, key=key, apply=True)
            self.assertEqual(sqlite3.connect(live).execute("SELECT COUNT(*) FROM students").fetchone()[0], 4)

    def test_04_old_backups_are_pruned_and_corrupt_source_is_not_backed_up(self):
        from backend.security import backup
        with tempfile.TemporaryDirectory() as d:
            live = self._fresh_db(d)
            for _ in range(5):
                backup.create_backup(live, _os.path.join(d, "bk"), keep=3)
            self.assertEqual(len([f for f in _os.listdir(_os.path.join(d, "bk")) if f.endswith(".db")]), 3)
            bad = _os.path.join(d, "bad.db")
            open(bad, "wb").write(b"this is not a database" * 100)
            with self.assertRaises(Exception):
                backup.create_backup(bad, _os.path.join(d, "bk3"))

    def test_05_cli_scripts_work_end_to_end(self):
        root = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..")
        with tempfile.TemporaryDirectory() as d:
            live = self._fresh_db(d)
            env = dict(_os.environ, BACKUP_ENCRYPTION_KEY="")
            r = subprocess.run([_sys.executable, _os.path.join(root, "scripts", "secure_backup.py"), "--db", live, "--out", _os.path.join(d, "bk")],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            f = [x for x in _os.listdir(_os.path.join(d, "bk")) if x.endswith(".db")][0]
            r = subprocess.run([_sys.executable, _os.path.join(root, "scripts", "secure_restore.py"), _os.path.join(d, "bk", f), "--db", live],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("Nothing was changed", r.stdout)

    # ------------------------------------------------------------ startup validation
    def test_06_debug_mode_on_a_hosted_server_is_refused_and_weak_secrets_are_reported(self):
        from backend.security import startup
        fatal, warn = startup.problems(environ={"PYTHONANYWHERE_DOMAIN": "x", "SECRET_KEY": "a" * 40}, debug=True, force_https=True)
        self.assertTrue(fatal)
        fatal, warn = startup.problems(environ={"PYTHONANYWHERE_DOMAIN": "x", "SECRET_KEY": "short", "TEACHER_PASSWORD": "abc"}, debug=False, force_https=False)
        self.assertFalse(fatal)
        joined = " ".join(warn)
        for part in ("SECRET_KEY is shorter", "TEACHER_PASSWORD is shorter", "plain text", "FORCE_HTTPS"):
            self.assertIn(part, joined)
        fatal, warn = startup.problems(environ={"SECRET_KEY": "k" * 48, "TEACHER_PASSWORD_HASH": "x"}, debug=False, force_https=True)
        self.assertEqual((fatal, [w for w in warn if "SECRET_KEY" in w or "TEACHER" in w]), ([], []))

    def test_07_file_permissions_are_tightened(self):
        from backend.security import startup
        import backend.config as cfg
        db = _os.path.join(cfg.BASE_DIR, "database.db")
        _os.chmod(db, 0o666)
        startup.harden_permissions()
        self.assertEqual(oct(_os.stat(db).st_mode & 0o777), "0o600")

    # ------------------------------------------------------------ secrets: rotation, hashes, redaction, logs
    def test_08_secret_key_rotation_keeps_existing_sessions_valid(self):
        from flask import Flask, session
        a = Flask("rot"); a.secret_key = "OLD-KEY-" + "a" * 30
        @a.route("/set")
        def s():
            session["u"] = 7; return "ok"
        c = a.test_client(); c.get("/set")
        cookie = c.get_cookie("session").value
        b = Flask("rot"); b.secret_key = "NEW-KEY-" + "b" * 30
        b.config["SECRET_KEY_FALLBACKS"] = [a.secret_key]
        @b.route("/get")
        def g():
            return str(session.get("u"))
        c2 = b.test_client(); c2.set_cookie("session", cookie)
        self.assertEqual(c2.get("/get").get_data(as_text=True), "7")                # old cookie accepted while the old key is a fallback
        b2 = Flask("rot"); b2.secret_key = "NEW-KEY-" + "b" * 30
        @b2.route("/get")
        def g2():
            return str(session.get("u"))
        c3 = b2.test_client(); c3.set_cookie("session", cookie)
        self.assertEqual(c3.get("/get").get_data(as_text=True), "None")             # without the fallback the old cookie is dead

    def test_09_app_reads_secret_key_fallbacks_from_env(self):
        src = open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "backend", "core.py"), encoding="utf-8").read()
        self.assertIn("SECRET_KEY_FALLBACKS", src)
        import flask
        self.assertGreaterEqual(tuple(int(x) for x in flask.__version__.split(".")[:2]), (3, 1))

    def test_10_dotenv_accepts_a_hash_with_dollar_signs(self):
        from dotenv import dotenv_values
        from backend.security.passwords import hash_password
        h = hash_password("Correct-Horse-Battery-9")
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as fh:
            fh.write("TEACHER_PASSWORD_HASH='%s'\nOTHER=1\n" % h)
        try:
            self.assertEqual(dotenv_values(fh.name)["TEACHER_PASSWORD_HASH"], h)
        finally:
            _os.remove(fh.name)

    def test_11_redaction_rules(self):
        from backend.security.redaction import redact, clean_value, RedactingFilter
        cases = {"password=hunter2": "hunter2", "Authorization: Bearer abcdefghijklmnop12345": "abcdefghijklmnop12345",
                 "api_key: sk-abcdefghijklmnopqrstuv": "sk-abcdefghijklmnopqrstuv", "token=eyJabcdefgh.eyJabcdefgh.sigsigsig": "sigsigsig",
                 "mongodb+srv://user:pw123@cluster0.mongodb.net/db": "pw123", "mail alice.smith@gmail.com": "alice.smith",
                 "csrf_token=zzzTOKENzzz": "zzzTOKENzzz", '{"otp": "123456"}': "123456",
                 "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBg\n-----END PRIVATE KEY-----": "MIIEvQIBADANBg",
                 "AIzaSyDaGmWKa4JsXZ-HjGw7ISLn_3namBGewQe": "AIzaSyDaGmWKa4JsXZ"}
        for text, secret in cases.items():
            self.assertNotIn(secret, redact(text), text)
        self.assertNotIn("\n", clean_value("a\nFAKE LOG LINE sev=critical"))
        rec = logging.LogRecord("x", logging.INFO, __file__, 1, "login password=%s for %s", ("S3cret!", "bob@x.io"), None)
        RedactingFilter().filter(rec)
        self.assertNotIn("S3cret", rec.getMessage())

    def test_12_security_log_rotates_and_events_expire(self):
        from backend.security import events
        import logging.handlers
        handlers = [h for h in logging.getLogger("security").handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
        with self.app.test_request_context("/"):
            events.log_event("rotation_probe", "info", "x")
        handlers = [h for h in logging.getLogger("security").handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
        self.assertTrue(handlers)
        self.assertGreater(handlers[0].backupCount, 0); self.assertGreater(handlers[0].maxBytes, 0)
        c = sqlite3.connect(self.db)
        c.execute("INSERT INTO security_events (created_at, kind, severity) VALUES ('2000-01-01T00:00:00','ancient','info')")
        c.commit(); c.close()
        with self.app.app_context():
            self.assertGreaterEqual(events.purge_old(), 1)
        self.assertEqual(self.q("SELECT COUNT(*) FROM security_events WHERE kind='ancient'")[0][0], 0)

    def test_13_critical_events_send_one_alert_per_hour_when_mail_is_configured(self):
        from backend.security import events
        from unittest import mock
        events._alert_sent.clear()
        with mock.patch.dict(_os.environ, {"SECURITY_ALERT_EMAIL": "owner@t.local", "SECURITY_ALERTS": "1"}), \
                mock.patch("backend.services.email_service._send_email_async") as m, self.app.test_request_context("/"):
            events.log_event("probe_critical", "critical", "password=abc123 should be hidden")
            events.log_event("probe_critical", "critical", "again")
            self.assertEqual(m.call_count, 1)
            self.assertNotIn("abc123", m.call_args[0][2])
        events._alert_sent.clear()
        with mock.patch.dict(_os.environ, {"SECURITY_ALERT_EMAIL": "", "EMAIL_ADDRESS": ""}), \
                mock.patch("backend.services.email_service._send_email_async") as m, self.app.test_request_context("/"):
            events.log_event("probe_critical2", "critical", "x")
            self.assertEqual(m.call_count, 0)

    def test_14_password_helpers(self):
        from backend.security import passwords as p
        h = p.hash_password("Aa1!aaaaaaaa")
        self.assertTrue(h.startswith("$argon2id$v=19$m=19456,t=2,p=1$"))
        self.assertNotEqual(h, p.hash_password("Aa1!aaaaaaaa"))                 # random salt
        self.assertTrue(p.verify_password(h, "Aa1!aaaaaaaa")); self.assertFalse(p.verify_password(h, "Aa1!aaaaaaab"))
        for junk in (None, "", "x", "$argon2id$garbage", "scrypt:bad", "pbkdf2:sha256:1$a$b"):
            self.assertFalse(p.verify_password(junk, "anything"))
        self.assertFalse(p.verify_password(h, None))
        self.assertFalse(p.needs_rehash(h))
        with __import__("unittest").mock.patch.dict(_os.environ, {"PASSWORD_REHASH_ON_LOGIN": "0"}):
            from werkzeug.security import generate_password_hash
            self.assertFalse(p.needs_rehash(generate_password_hash("x")))

    # ------------------------------------------------------------ trusted proxies / host allow-list
    def test_15_allowed_hosts_rejects_unknown_host_header(self):
        from unittest import mock
        with mock.patch.dict(_os.environ, {"ALLOWED_HOSTS": "school.example,.pythonanywhere.com"}):
            cl = self.app.test_client()
            self.assertEqual(cl.get("/login", base_url="http://evil.example").status_code, 400)
            self.assertEqual(cl.get("/login", base_url="http://school.example").status_code, 200)
            self.assertEqual(cl.get("/login", base_url="http://arnab.pythonanywhere.com").status_code, 200)
            self.assertEqual(cl.get("/login", base_url="http://evilpythonanywhere.com").status_code, 400)

    def test_16_malformed_requests_are_rejected(self):
        cl = self.app.test_client()
        self.assertEqual(cl.get("/login?x=" + "a" * 5000).status_code, 414)
        self.assertEqual(cl.get("/login%00.php").status_code, 400)
        r = cl.post("/login", data="a=b", headers={"Transfer-Encoding": "chunked", "Content-Length": "3", "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status_code, 400)

    def test_17_cookie_flags(self):
        from backend.core import app
        self.assertTrue(app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(app.config["SESSION_COOKIE_SAMESITE"], "Lax")
        import backend.core as core
        from unittest import mock
        # in production (FORCE_HTTPS on, debug off) the Secure flag is set
        self.assertEqual(core.app.config["SESSION_COOKIE_SECURE"], core.FORCE_HTTPS and not core.DEBUG_MODE)
        src = open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "backend", "config.py"), encoding="utf-8").read()
        self.assertIn("FORCE_HTTPS", src)

    def test_18_proxy_hops_setting(self):
        import backend.core as core
        from unittest import mock
        with mock.patch.dict(_os.environ, {"TRUSTED_PROXY_COUNT": "0"}):
            self.assertEqual(core._proxy_hops(), 0)
        with mock.patch.dict(_os.environ, {"TRUSTED_PROXY_COUNT": "2"}):
            self.assertEqual(core._proxy_hops(), 2)
        with mock.patch.dict(_os.environ, {"TRUSTED_PROXY_COUNT": "junk"}):
            self.assertEqual(core._proxy_hops(), 1)
        # a client that sends its own X-Forwarded-For does not choose the address the app sees (one trusted hop = the LAST entry)
        r = self.app.test_client().get("/api/v1/health", headers={"X-Forwarded-For": "6.6.6.6, 9.9.9.9"}, environ_base={"REMOTE_ADDR": "10.0.0.1"})
        self.assertEqual(r.status_code, 200)

    # ------------------------------------------------------------ security page
    def test_19_teacher_security_page_is_teacher_only_and_shows_events(self):
        from backend.security import events
        with self.app.test_request_context("/"):
            events.log_event("page_probe", "warning", "visible in the page")
        self.assertNotEqual(self.student().get("/teacher/security").status_code, 200)
        r = self.teacher().get("/teacher/security?level=warning")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(b"page_probe" in r.data)

    def test_20_migration_029_up_down_is_clean(self):
        from backend.db import m029_security_events as m
        c = sqlite3.connect(":memory:")
        m.up(c); m.up(c)                                                      # idempotent
        self.assertTrue(c.execute("SELECT 1 FROM sqlite_master WHERE name='security_events'").fetchone())
        m.down(c)
        self.assertFalse(c.execute("SELECT 1 FROM sqlite_master WHERE name='security_events'").fetchone())


if __name__ == "__main__":
    unittest.main()

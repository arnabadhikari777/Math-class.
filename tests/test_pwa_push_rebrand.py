# -*- coding: utf-8 -*-
"""PWA files, Web Push plumbing and the "Unpredictable Class" branding.

Everything here runs against a temporary copy of the project. What it can NOT prove (a real Android install, a real
FCM delivery, a real permission prompt) is listed in the delivery report as NOT VERIFIED; the service-worker behaviour is
checked by running static/sw.js in node with a stubbed worker scope (a simulation, not a device)."""
import base64, io, json, os, re, shutil, subprocess, sys, unittest
from unittest import mock

from appcase import AppCase, CSRF  # noqa: E402

from PIL import Image  # noqa: E402


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def fake_subscription(host="fcm.googleapis.com", tail="abc"):
    """A structurally valid subscription: 65-byte uncompressed P-256 point + 16-byte auth secret."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": "https://%s/fcm/send/%s" % (host, tail), "keys": {"p256dh": _b64(pub), "auth": _b64(os.urandom(16))}}


class PwaFiles(AppCase):
    def j(self, path="/manifest.json"):
        r = self.app.test_client().get(path)
        self.assertEqual(r.status_code, 200)
        return r, json.loads(r.get_data(as_text=True))

    def test_manifest_is_valid_and_branded(self):
        r, m = self.j()
        self.assertIn("application/manifest+json", r.headers["Content-Type"])
        self.assertEqual(m["name"], "Unpredictable Class")
        self.assertTrue(m["short_name"] == "Unpredictable Class")
        for key in ("id", "start_url", "scope", "theme_color", "background_color"):
            self.assertTrue(m.get(key), key)
        self.assertEqual(m["display"], "standalone")
        self.assertTrue(m["start_url"].startswith(m["scope"]))
        self.assertIs(m.get("prefer_related_applications"), False)

    def test_icons_are_real_pngs_with_right_size_type_and_purpose(self):
        c = self.app.test_client()
        _, m = self.j()
        seen = set()
        for ic in m["icons"]:
            r = c.get(ic["src"])
            self.assertEqual(r.status_code, 200, ic["src"])
            self.assertEqual(r.headers["Content-Type"], "image/png", ic["src"])
            data = r.get_data()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", ic["src"])           # not JPEG data with a .png name
            im = Image.open(io.BytesIO(data))
            self.assertEqual("%dx%d" % im.size, ic["sizes"], ic["src"])
            seen.add((ic["sizes"], ic["purpose"]))
        self.assertTrue({("192x192", "any"), ("512x512", "any"), ("192x192", "maskable"), ("512x512", "maskable")} <= seen)

    def test_any_icons_have_transparent_corners_and_maskable_ones_are_padded_and_opaque(self):
        root = os.path.join(self.proj, "static", "icons")
        for n in (192, 512):
            any_ = Image.open(os.path.join(root, "icon-%d.png" % n)).convert("RGBA")
            self.assertEqual(any_.getpixel((0, 0))[3], 0, "corner of the 'any' icon must be transparent, not black")
            self.assertEqual(any_.getpixel((n // 2, n // 2))[3], 255)
            mk = Image.open(os.path.join(root, "icon-%d-maskable.png" % n)).convert("RGBA")
            self.assertEqual(mk.getpixel((0, 0))[3], 255)
            self.assertNotEqual(mk.getpixel((0, 0))[:3], (0, 0, 0), "maskable background must not be black")
            bg = mk.getpixel((0, 0))
            # the artwork must sit inside the 80% safe zone: the outer 10% ring is pure background
            ring = int(n * 0.10)
            for x, y in ((ring - 1, n // 2), (n - ring, n // 2), (n // 2, ring - 1), (n // 2, n - ring)):
                self.assertEqual(mk.getpixel((x, y)), bg)
        apple = Image.open(os.path.join(root, "icon-180.png"))
        self.assertEqual(apple.size, (180, 180))
        self.assertEqual(apple.convert("RGBA").getpixel((0, 0))[3], 255, "iOS fills transparency with black")

    def test_every_kind_of_page_links_the_manifest_and_uses_the_new_name(self):
        pages = {"public": self.app.test_client().get("/"), "login": self.app.test_client().get("/login"),
                 "register": self.app.test_client().get("/register"), "download": self.app.test_client().get("/download"),
                 "contact": self.app.test_client().get("/contact"),
                 "teacher": self.teacher().get("/teacher/dashboard"), "student": self.student().get("/dashboard")}
        for name, r in pages.items():
            self.assertEqual(r.status_code, 200, name)
            html = r.get_data(as_text=True)
            self.assertIn('rel="manifest"', html, name)
            self.assertIn("Unpredictable Class", html, name)
            for old in ("Math Class", "Arnab Math Class", "MathMania"):          # the old site names must be gone
                self.assertNotIn(old, html, name)
            self.assertRegex(html, r"<title>[^<]*Unpredictable Class</title>", name)
            self.assertIn('rel="apple-touch-icon"', html, name)

    def test_install_page_does_not_promise_what_a_shortcut_cannot_do(self):
        html = self.app.test_client().get("/download").get_data(as_text=True)
        self.assertIn("Install app", html)
        self.assertRegex(html, r"Add to Home screen</strong>, Chrome will make a plain shortcut")
        self.assertNotRegex(html, r"Install app</strong> or <strong>Add to Home screen")

    def test_service_worker_headers_scope_and_cache_policy(self):
        r = self.app.test_client().get("/sw.js")
        self.assertEqual(r.headers["Cache-Control"], "no-cache")
        self.assertEqual(r.headers["Service-Worker-Allowed"], "/")
        self.assertIn("javascript", r.headers["Content-Type"])
        js = r.get_data(as_text=True)
        self.assertIn("unpredictable-class-v17", js)
        self.assertNotIn("Arnab Math Class", js)
        self.assertNotIn("Math Class", js)
        self.assertIn("filter((k) => k !== CACHE_NAME)", js)                     # old caches are deleted on activate
        # every precached file exists, and none of them is a page or an API response
        c = self.app.test_client()
        for url in re.findall(r"'(/static/[^']+)'", js.split("const PRECACHE")[1].split("];")[0]):
            self.assertEqual(c.get(url).status_code, 200, url)
        self.assertNotRegex(js.split("const PRECACHE")[1].split("];")[0], r"'/(api|dashboard|teacher|chat)")

    def test_registration_code_uses_root_scope_and_bypasses_http_cache(self):
        html = self.app.test_client().get("/login").get_data(as_text=True)
        self.assertIn("register('/sw.js', { scope: '/', updateViaCache: 'none' })", html)

    @unittest.skipUnless(shutil.which("node"), "node is needed to run the service worker")
    def test_service_worker_runs_push_click_and_never_caches_private_pages(self):
        script = os.path.join(self.proj, "tests", "js", "sw_behaviour.test.js")
        r = subprocess.run(["node", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class PushClientLogic(unittest.TestCase):
    """The browser-side permission / subscription logic, in jsdom with a mocked browser (skipped without node + jsdom)."""

    def test_push_ui_flows_in_jsdom(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        probe = subprocess.run(["node", "-e", "require('jsdom')"], capture_output=True, cwd=root)
        if probe.returncode:
            self.skipTest("jsdom is not installed (npm install jsdom)")
        r = subprocess.run(["node", os.path.join(root, "tests", "js", "push_ui.dom.test.js")], capture_output=True, text=True, timeout=120, cwd=root)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class PushBackend(AppCase):
    def setUp(self):
        from backend.services import push_service
        self.ps = push_service
        self.cl = self.student()

    def sub(self, cl, body, path="/api/push/subscribe"):
        return cl.post(path, json=body, headers={"X-CSRFToken": CSRF})

    def rows(self):
        return self.q("SELECT * FROM push_subscriptions WHERE student_id=?", self.stu)

    def test_public_key_endpoint_returns_the_configured_key(self):
        from backend.routes.web import notifications
        with mock.patch.object(notifications, "VAPID_PUBLIC_KEY", "PUBLIC-KEY-VALUE"):
            self.assertEqual(self.app.test_client().get("/api/push/public-key").get_json()["publicKey"], "PUBLIC-KEY-VALUE")

    def test_subscribe_saves_to_the_logged_in_student_once_and_status_reports_it(self):
        s = fake_subscription(tail="dev-one")
        self.assertTrue(self.sub(self.cl, s).get_json()["ok"])
        self.assertTrue(self.sub(self.cl, s).get_json()["ok"])                  # same device again: no duplicate
        rows = [r for r in self.rows() if r["endpoint"] == s["endpoint"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["student_id"], self.stu)
        st = self.sub(self.cl, {"endpoint": s["endpoint"]}, "/api/push/status").get_json()
        self.assertTrue(st["this_device_saved"])
        self.assertFalse(self.sub(self.cl, {"endpoint": "https://fcm.googleapis.com/fcm/send/unknown"}, "/api/push/status")
                         .get_json()["this_device_saved"])

    def test_anonymous_cannot_subscribe_or_read_status(self):
        anon = self.app.test_client()
        for path in ("/api/push/subscribe", "/api/push/status", "/api/push/unsubscribe"):
            r = anon.post(path, json=fake_subscription(), headers={"X-CSRFToken": CSRF})
            self.assertIn(r.status_code, (301, 302, 303, 400, 401, 403), path)
        self.assertEqual(len([r for r in self.rows() if "anon" in r["endpoint"]]), 0)

    def test_bad_or_foreign_endpoints_are_rejected(self):
        self.assertEqual(self.sub(self.cl, fake_subscription(host="evil.example.com")).status_code, 400)
        self.assertEqual(self.sub(self.cl, fake_subscription(host="169.254.169.254")).status_code, 400)
        bad = fake_subscription(); bad["keys"]["p256dh"] = "AAAA"
        self.assertEqual(self.sub(self.cl, bad).status_code, 400)

    def test_device_cannot_be_hijacked_by_another_account_with_different_keys(self):
        from werkzeug.security import generate_password_hash
        from datetime import datetime
        import sqlite3
        c = sqlite3.connect(self.db)
        other = c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
                          " VALUES ('Eve','TEN','9','e@t.local','9',?,1,?,0,0)", (generate_password_hash("EvePass12345"), datetime.now().isoformat())).lastrowid
        c.commit(); c.close()
        mine = fake_subscription(tail="mine-device")
        self.sub(self.cl, mine)
        eve = self.app.test_client()
        with eve.session_transaction() as s:
            s.update(student_id=other, student_name="Eve", student_class="TEN", sv=0, _csrf_token=CSRF)
        stolen = {"endpoint": mine["endpoint"], "keys": fake_subscription()["keys"]}
        self.assertEqual(self.sub(eve, stolen).status_code, 409)
        self.assertEqual(self.sub(eve, {"endpoint": mine["endpoint"]}, "/api/push/unsubscribe").get_json()["ok"], True)
        self.assertTrue([r for r in self.rows() if r["endpoint"] == mine["endpoint"]], "Eve must not be able to delete Sam's device")

    def test_unsubscribe_removes_only_this_device_and_resubscribe_works(self):
        a, b = fake_subscription(tail="dev-a"), fake_subscription(tail="dev-b")
        self.sub(self.cl, a); self.sub(self.cl, b)
        self.sub(self.cl, {"endpoint": a["endpoint"]}, "/api/push/unsubscribe")
        eps = {r["endpoint"] for r in self.rows()}
        self.assertNotIn(a["endpoint"], eps)
        self.assertIn(b["endpoint"], eps)
        self.sub(self.cl, a)                                                      # re-subscribe
        self.assertIn(a["endpoint"], {r["endpoint"] for r in self.rows()})

    def test_device_list_is_bounded(self):
        for i in range(14):
            self.sub(self.cl, fake_subscription(tail="bulk-%d" % i))
        self.assertLessEqual(len(self.rows()), 10)

    # -------------------------------------------------- key pair / configuration
    def test_vapid_problems_flags_missing_and_mismatched_keys_but_accepts_a_real_pair(self):
        from py_vapid import Vapid
        from cryptography.hazmat.primitives import serialization
        v1, v2 = Vapid(), Vapid()
        v1.generate_keys(); v2.generate_keys()
        raw = lambda v: _b64(v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
        priv = lambda v: _b64(v.private_key.private_numbers().private_value.to_bytes(32, "big"))
        ps = self.ps
        with mock.patch.object(ps, "VAPID_PUBLIC_KEY", raw(v1)), mock.patch.object(ps, "VAPID_PRIVATE_KEY", priv(v1)), \
                mock.patch.object(ps, "VAPID_CLAIMS_EMAIL", "t@example.com"):
            self.assertEqual(ps.vapid_problems(), [])
        with mock.patch.object(ps, "VAPID_PUBLIC_KEY", raw(v2)), mock.patch.object(ps, "VAPID_PRIVATE_KEY", priv(v1)), \
                mock.patch.object(ps, "VAPID_CLAIMS_EMAIL", "t@example.com"):
            self.assertTrue(any("does not belong" in p for p in ps.vapid_problems()))
        with mock.patch.object(ps, "VAPID_PUBLIC_KEY", ""), mock.patch.object(ps, "VAPID_PRIVATE_KEY", ""), \
                mock.patch.object(ps, "VAPID_CLAIMS_EMAIL", ""):
            probs = " ".join(ps.vapid_problems())
            self.assertIn("VAPID_PUBLIC_KEY is empty", probs); self.assertIn("VAPID_CLAIMS_EMAIL", probs)
            self.assertNotIn("PRIVATE-SECRET", probs)

    # -------------------------------------------------- delivery (the push service itself is faked)
    def enable_push(self):
        ps = self.ps
        return [mock.patch.object(ps, "PUSH_ENABLED", True), mock.patch.object(ps, "WEBPUSH_OK", True),
                mock.patch.object(ps, "VAPID_PRIVATE_KEY", "k"), mock.patch.object(ps, "VAPID_CLAIMS_EMAIL", "t@example.com"),
                mock.patch.object(ps.config, "PUSH_WORKER_MODE", "external")]

    def run_delivery(self, fake):
        from backend.services import notification_service
        patches = self.enable_push() + [mock.patch.object(self.ps, "webpush", fake, create=True)]
        for p in patches: p.start()
        try:
            notification_service.notify_student(self.stu, "New test", "Algebra 1 is live", "/tests")
            return self.ps.process_due(budget=5)
        finally:
            for p in patches: p.stop()

    def reset(self):
        import sqlite3
        c = sqlite3.connect(self.db)
        c.execute("DELETE FROM push_subscriptions"); c.execute("DELETE FROM push_outbox"); c.execute("DELETE FROM student_settings") if self.q("SELECT name FROM sqlite_master WHERE name='student_settings'") else None
        c.commit(); c.close()

    def test_a_notification_reaches_the_students_device_with_branded_payload_and_click_target(self):
        self.reset()
        s = fake_subscription(tail="deliver"); self.sub(self.cl, s)
        sent = []
        self.assertEqual(self.run_delivery(lambda **kw: sent.append(kw)), 1)
        self.assertEqual(sent[0]["subscription_info"]["endpoint"], s["endpoint"])
        payload = json.loads(sent[0]["data"])
        self.assertEqual((payload["title"], payload["url"]), ("New test", "/tests"))
        self.assertTrue(payload["icon"].startswith("/static/icons/"))
        self.assertEqual(self.q("SELECT status FROM push_outbox")[0][0], "sent")

    def test_expired_subscription_is_removed_and_a_server_error_is_retried(self):
        self.reset()
        gone = fake_subscription(tail="gone"); self.sub(self.cl, gone)
        class Resp: status_code = 410; headers = {}
        def raise_gone(**kw):
            e = self.ps.WebPushException("gone"); e.response = Resp(); raise e
        self.run_delivery(raise_gone)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.q("SELECT status FROM push_outbox")[0][0], "gone")
        self.reset()
        flaky = fake_subscription(tail="flaky"); self.sub(self.cl, flaky)
        class R503: status_code = 503; headers = {}
        def raise_503(**kw):
            e = self.ps.WebPushException("busy"); e.response = R503(); raise e
        self.run_delivery(raise_503)
        self.assertEqual(len(self.rows()), 1)                                       # kept: it is only a temporary failure
        row = self.q("SELECT status, attempts, last_error FROM push_outbox")[0]
        self.assertEqual((row["status"], row["attempts"], row["last_error"]), ("pending", 1, "HTTP 503"))   # error is recorded, not swallowed

    def test_notification_preferences_are_respected(self):
        for field, expect_rows in (("notif_push", 0), ("notif_chat", 0)):
            self.reset()
            self.sub(self.cl, fake_subscription(tail="pref-" + field))
            data = {"notif_chat": "1", "notif_doubt": "1", "notif_push": "1"}
            data.pop(field)
            self.assertIn(self.post(self.cl, "/settings/save/notifications", data).status_code, (200, 302))
            from backend.services import notification_service
            patches = self.enable_push()
            for p in patches: p.start()
            try:
                if field == "notif_chat":
                    notification_service.notify_student(self.stu, "Chat", "hi", "/chat/1", notif_type="chat")
                else:
                    notification_service.notify_student(self.stu, "New test", "x", "/tests", notif_type="info")
            finally:
                for p in patches: p.stop()
            self.assertEqual(len(self.q("SELECT * FROM push_outbox")), expect_rows, field)
        self.post(self.cl, "/settings/save/notifications", {"notif_chat": "1", "notif_doubt": "1", "notif_push": "1"})

    def test_settings_page_shows_device_controls_only_when_the_server_can_push(self):
        from backend.middleware import context
        html = self.cl.get("/settings").get_data(as_text=True)
        self.assertIn("This device", html)
        self.assertNotIn('id="pushBoxS"', html)                                     # the test env has no VAPID keys: honest note instead
        self.assertIn("not set up for them", html)
        with mock.patch.object(context, "PUSH_ENABLED", True):
            html = self.cl.get("/settings").get_data(as_text=True)
        for needle in ('id="pushBoxS"', 'id="pushEnableBtnS"', 'id="pushDisableBtnS"', 'id="pushStatusS"'):
            self.assertIn(needle, html)


class Rebrand(AppCase):
    def test_public_name_everywhere_and_internal_names_untouched(self):
        from backend import config
        self.assertEqual(config.SITE_NAME, "Unpredictable Class")
        self.assertEqual(os.environ.get("EMAIL_SENDER_NAME") or config.EMAIL_SENDER_NAME, config.EMAIL_SENDER_NAME)
        pdf = open(os.path.join(self.proj, "backend", "services", "pdf_service.py"), encoding="utf-8").read()
        self.assertIn("Unpredictable Class — Student Answer Sheet", pdf)
        self.assertNotIn("Math Class", pdf)
        # a branding change only: env var names, tables and routes keep their names
        env = open(os.path.join(self.proj, ".env.example"), encoding="utf-8").read()
        for name in ("EMAIL_SENDER_NAME=", "VAPID_PUBLIC_KEY=", "PUSH_ENABLED="):
            self.assertIn(name, env)
        self.assertEqual(len(self.q("SELECT name FROM sqlite_master WHERE name IN ('students','push_subscriptions','notifications')")), 3)

    def test_otp_email_text_and_sender_use_the_new_name(self):
        from backend.services import email_service
        for purpose in ("registration", "password_reset"):
            subject, body = email_service._otp_texts("123456", purpose)[:2]
            self.assertIn("Unpredictable Class", subject)
            self.assertNotIn("Math Class", subject + body)
        captured = {}
        def fake_attempt(port, address, password, to_email, raw, host=None):
            captured["raw"] = raw
            return True, "send", None
        with mock.patch.object(email_service, "config_problem", return_value=None), \
                mock.patch.object(email_service, "_attempt", fake_attempt), \
                mock.patch.object(email_service, "EMAIL_ADDRESS", "from@test.local"), \
                mock.patch.object(email_service, "EMAIL_SENDER_NAME", "Unpredictable Class"):
            self.assertTrue(email_service.send_message("a@b.test", "Subject", "Body").ok)
        self.assertIn("From: Unpredictable Class <from@test.local>", captured["raw"])


if __name__ == "__main__":
    unittest.main()

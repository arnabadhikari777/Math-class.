# -*- coding: utf-8 -*-
"""Unpredictable Class side of the Chat Status Engine: config validation, signed tokens, receipt-event rules, privacy, read-only
impersonation, push hand-over, CSP - and that everything stays inert while the engine is off."""
import base64
import hashlib
import hmac
import json
import sqlite3
import time
import unittest
from datetime import datetime
from unittest import mock

from werkzeug.security import generate_password_hash

from appcase import AppCase, CSRF

SECRET = "s3cret-" + "x" * 40
API = "https://chat-status-engine.vercel.app"


def decode(token, secret=SECRET):
    head, body, sig = token.split(".")
    want = base64.urlsafe_b64encode(hmac.new(secret.encode(), ("%s.%s" % (head, body)).encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    assert hmac.compare_digest(want, sig), "bad signature"
    assert json.loads(base64.urlsafe_b64decode(head + "==="))["alg"] == "HS256"
    return json.loads(base64.urlsafe_b64decode(body + "==="))


class EngineTests(AppCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = sqlite3.connect(cls.db)
        ids = []
        for name in ("Ana", "Bob", "Cy"):
            ids.append(c.execute(
                "INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
                " VALUES (?,?,?,?,?,?,1,?,0,0)",
                (name, "TEN", "9", name.lower() + "@t.local", "1", generate_password_hash("StudentPass123"),
                 datetime.now().isoformat())).lastrowid)
        c.commit(); c.close()
        cls.ana, cls.bob, cls.cy = ids
        from backend import config
        cls.config = config

    def setUp(self):
        self.patches = [mock.patch.object(self.config, k, v) for k, v in {
            "CHAT_STATUS_ENABLED": True, "CHAT_STATUS_API_URL": API, "CHAT_STATUS_JWT_SECRET": SECRET,
            "CHAT_STATUS_TOKEN_TTL_SECONDS": 300, "CHAT_PUSH_SENDER": "python"}.items()]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def as_(self, sid, name="X"):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s.update(student_id=sid, student_name=name, student_class="TEN", sv=0, _csrf_token=CSRF)
        return cl

    def js(self, cl, method, url, body=None):
        kw = {"headers": {"X-CSRFToken": CSRF}}
        if body is not None:
            kw["json"] = body
        r = getattr(cl, method)(url, **kw)
        return r.status_code, r.get_json()

    def convo(self):
        a = self.as_(self.ana)
        return self.js(a, "post", "/api/chat/start", {"student_id": self.bob})[1]["data"]["conversation_id"]

    def send(self, client, cid, text="hello"):
        st, d = self.js(client, "post", "/api/chat/c/%d/messages" % cid, {"uuid": "u%s%d" % (time.time_ns(), cid), "body": text})
        self.assertEqual(st, 201, d)
        return d["data"]["message"]

    # ------------------------------------------------------------------ configuration
    def test_01_config_validation_is_clear_and_never_crashes(self):
        f = self.config._chat_status_problems
        self.assertEqual(f(), [])
        with mock.patch.object(self.config, "CHAT_STATUS_API_URL", "http://x.vercel.app"):
            self.assertTrue(any("https://" in p for p in f()))
        with mock.patch.object(self.config, "CHAT_STATUS_API_URL", "https://x.vercel.app/api"):
            self.assertTrue(any("origin" in p for p in f()))
        with mock.patch.object(self.config, "CHAT_STATUS_API_URL", ""):
            self.assertTrue(any("CHAT_STATUS_API_URL" in p for p in f()))
        with mock.patch.object(self.config, "CHAT_STATUS_JWT_SECRET", "short"):
            self.assertTrue(any("32" in p for p in f()))

    def test_02_disabled_engine_changes_nothing(self):
        with mock.patch.object(self.config, "CHAT_STATUS_ENABLED", False):
            a, cid = self.as_(self.ana), self.convo()
            st, d = self.js(a, "get", "/api/chat/status-token")
            self.assertEqual((st, d["data"]), (200, {"enabled": False}))
            self.assertNotIn("engine", self.send(a, cid, "no engine"))
            self.assertEqual(self.js(a, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": "sent", "ids": [1]})[1]["data"]["events"], [])

    # ------------------------------------------------------------------ status token
    def test_03_token_is_signed_short_lived_and_secret_free(self):
        cid = self.convo()
        r = self.as_(self.ana).get("/api/chat/status-token")
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        d = r.get_json()["data"]
        self.assertNotIn(SECRET, r.get_data(as_text=True))
        self.assertEqual((d["enabled"], d["api_url"], d["expires_in"], d["readonly"]), (True, API, 300, False))
        c = decode(d["token"])
        self.assertEqual((c["sid"], c["typ"], c["iss"], c["aud"], c["ro"], c["exp"] - c["iat"]), (self.ana, "status", "arnab-math-class", "chat-status-engine", False, 300))
        self.assertIn(self.bob, c["peers"]); self.assertNotIn(self.cy, c["peers"])
        self.assertTrue(c["pls"])
        for forbidden in ("secret", "VAPID", "MONGODB"):
            self.assertNotIn(forbidden.lower(), json.dumps(d).lower())

    def test_04_token_carries_the_existing_last_seen_privacy_setting(self):
        self.convo()
        from backend.db.connection import get_db
        from backend.services import settings_service
        self.assertTrue(decode(self.as_(self.bob).get("/api/chat/status-token").get_json()["data"]["token"])["pls"])   # default: shared
        with get_db() as conn:
            settings_service.update(conn, self.bob, {"chat_show_last_seen": False})
            conn.commit()
        try:
            self.assertFalse(decode(self.as_(self.bob).get("/api/chat/status-token").get_json()["data"]["token"])["pls"])
            # the chat API reports the same decision to the browser, and hides online/last seen
            cid = self.convo()
            self.js(self.as_(self.bob), "get", "/api/chat/c/%d/messages" % cid)          # Bob touches the site
            peer = self.js(self.as_(self.ana), "get", "/api/chat/c/%d/messages" % cid)[1]["data"]["peer"]
            self.assertFalse(peer["shared"]); self.assertFalse(peer["online"]); self.assertIsNone(peer["last_seen"])
        finally:
            with get_db() as conn:
                settings_service.update(conn, self.bob, {"chat_show_last_seen": True})
                conn.commit()

    def test_05_view_as_student_gets_a_read_only_token_and_no_receipts(self):
        cid = self.convo()
        t = self.app.test_client()
        with t.session_transaction() as s:
            s.update(student_id=self.ana, student_name="Ana", student_class="TEN", sv=0, _csrf_token=CSRF,
                     impersonating=True, impersonation_started=datetime.now().isoformat(), is_teacher=True)
        d = self.js(t, "get", "/api/chat/status-token")[1]["data"]
        self.assertTrue(d["readonly"]); self.assertTrue(decode(d["token"])["ro"])
        st, body = self.js(t, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": "seen", "ids": [1]})
        self.assertEqual(st, 403)                                  # refused by the global read-only rule for view-as sessions
        self.assertNotIn("events", json.dumps(body))

    def test_06_anonymous_gets_nothing(self):
        cl = self.app.test_client()
        self.assertEqual(cl.get("/api/chat/status-token").status_code, 401)
        self.assertIn(cl.post("/api/chat/c/1/receipt-events", json={"action": "sent", "ids": [1]}).status_code, (400, 401, 403))   # CSRF / login layer

    # ------------------------------------------------------------------ receipt events
    def test_07_sent_event_comes_with_the_message_and_is_bound_to_it(self):
        a, cid = self.as_(self.ana), self.convo()
        m = self.send(a, cid)
        c = decode(m["engine"]["sent"])
        self.assertEqual((c["typ"], c["act"], c["mid"], c["cid"], c["snd"], c["rcp"], c["sid"]), ("event", "sent", m["id"], cid, self.ana, self.bob, self.ana))
        self.assertTrue(c["jti"]); self.assertNotIn("notify", m["engine"])      # python stays the push sender

    def test_08_delivered_and_seen_events_only_after_sqlite_says_so(self):
        a, b, cid = self.as_(self.ana), self.as_(self.bob), self.convo()
        mid = self.send(a, cid)["id"]
        ask = lambda cl, act: self.js(cl, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": act, "ids": [mid]})[1]["data"]["events"]
        self.assertEqual(ask(b, "delivered"), [])                 # SQLite still says "sent"
        self.assertEqual(ask(b, "seen"), [])
        self.js(b, "get", "/api/chat/c/%d/messages" % cid)         # Bob's app loads it -> SQLite "delivered"
        ev = ask(b, "delivered")
        self.assertEqual(len(ev), 1)
        c = decode(ev[0]["token"]); self.assertEqual((c["act"], c["sid"], c["snd"], c["rcp"], c["mid"]), ("delivered", self.bob, self.ana, self.bob, mid))
        self.assertEqual(ask(b, "seen"), [])                      # delivered is not seen
        self.js(b, "post", "/api/chat/c/%d/seen" % cid, {"upto": mid})
        self.assertEqual(len(ask(b, "seen")), 1)
        # the sender can never obtain delivered/seen tokens, only "sent" for their own message
        self.assertEqual(ask(a, "delivered"), []); self.assertEqual(ask(a, "seen"), [])
        self.assertEqual(len(ask(a, "sent")), 1)
        self.assertEqual(ask(b, "sent"), [])                      # the recipient cannot claim "sent"

    def test_09_receipt_events_validate_membership_ids_and_actions(self):
        a, cid = self.as_(self.ana), self.convo()
        mid = self.send(a, cid)["id"]
        cy = self.as_(self.cy)
        self.assertEqual(self.js(cy, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": "sent", "ids": [mid]})[0], 404)
        self.assertEqual(self.js(a, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": "bogus", "ids": [mid]})[0], 400)
        junk = self.js(a, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": "sent", "ids": ["x", -1, 0, None, 99999, mid]})[1]["data"]["events"]
        self.assertEqual([e["id"] for e in junk], [mid])
        many = self.js(a, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": "sent", "ids": list(range(1, 500))})[1]["data"]["events"]
        self.assertLessEqual(len(many), 50)
        # a message id from ANOTHER conversation never yields an event for this one
        other = self.js(self.as_(self.bob), "post", "/api/chat/start", {"student_id": self.cy})[1]["data"]["conversation_id"]
        omid = self.send(self.as_(self.bob), other)["id"]
        self.assertEqual(self.js(a, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": "sent", "ids": [omid]})[1]["data"]["events"], [])

    # ------------------------------------------------------------------ push hand-over
    def test_10_python_is_the_default_chat_push_sender(self):
        a, cid = self.as_(self.ana), self.convo()
        with mock.patch("backend.services.chat_service.notify_student", return_value=True) as ns:
            m = self.send(a, cid, "python sender")
        self.assertTrue(ns.call_args.kwargs["push"], "python sender must still push by default")
        self.assertNotIn("notify", m["engine"])

    def test_11_rust_handover_never_sends_twice(self):
        a, cid = self.as_(self.ana), self.convo()
        with mock.patch.object(self.config, "CHAT_PUSH_SENDER", "rust"), \
             mock.patch("backend.services.chat_service.notify_student", return_value=True) as ns, \
             mock.patch("backend.services.chat_service._wants_push", return_value=True):
            m = self.send(a, cid, "rust sender")
        self.assertFalse(ns.call_args.kwargs["push"], "python must NOT push when rust is the chat sender")
        c = decode(m["engine"]["notify"])
        self.assertEqual((c["act"], c["snd"], c["rcp"], c["mid"], c["nm"]), ("notify", self.ana, self.bob, m["id"], "New message from Ana"))
        # recipient muted chat notifications -> no token, so no push from anywhere
        with mock.patch.object(self.config, "CHAT_PUSH_SENDER", "rust"), \
             mock.patch("backend.services.chat_service.notify_student", return_value=True), \
             mock.patch("backend.services.chat_service._wants_push", return_value=False):
            m2 = self.send(a, cid, "muted")
        self.assertNotIn("notify", m2["engine"])
        # bell entry not created (muted) -> no token either
        with mock.patch.object(self.config, "CHAT_PUSH_SENDER", "rust"), \
             mock.patch("backend.services.chat_service.notify_student", return_value=False), \
             mock.patch("backend.services.chat_service._wants_push", return_value=True):
            m3 = self.send(a, cid, "no bell")
        self.assertNotIn("notify", m3["engine"])

    def test_12_rust_sender_without_a_working_engine_falls_back_to_python(self):
        # (config import logic) CHAT_PUSH_SENDER=rust is ignored unless the engine itself is enabled
        from backend.services import chat_status_token as tok
        with mock.patch.object(self.config, "CHAT_STATUS_ENABLED", False), mock.patch.object(self.config, "CHAT_PUSH_SENDER", "rust"):
            self.assertFalse(tok.rust_sender_active())

    def test_13_announcement_push_ttl_untouched(self):
        self.assertEqual(self.config.ANNOUNCEMENT_PUSH_TTL_SECONDS, 259200)

    # ------------------------------------------------------------------ CSP
    def test_14_csp_allows_the_engine_origin_only_when_enabled(self):
        from backend.middleware import security
        with mock.patch.object(security, "CHAT_STATUS_ENABLED", True), mock.patch.object(security, "CHAT_STATUS_API_URL", API):
            self.assertIn("connect-src 'self'", security.build_csp("n"))
            self.assertIn(API, security.build_csp("n"))
        with mock.patch.object(security, "CHAT_STATUS_ENABLED", False), mock.patch.object(security, "CHAT_STATUS_API_URL", API):
            self.assertNotIn(API, security.build_csp("n"))

    def test_15_chat_pages_still_render_with_engine_on_and_off(self):
        a = self.as_(self.ana)
        self.assertEqual(a.get("/chat").status_code, 200)
        with mock.patch.object(self.config, "CHAT_STATUS_ENABLED", False):
            self.assertEqual(a.get("/chat").status_code, 200)

    # ------------------------------------------------------------------ red "seen" tick (CSS) and the DOM test of the engine client
    def test_16_seen_tick_is_red_everywhere_and_no_rule_turns_it_blue(self):
        import os, re
        css = open(os.path.join(self.proj, "static", "css", "chat.css"), encoding="utf-8").read()
        rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        def final_color(selector):
            last = None
            for sel, body in rules:
                if selector in [x.strip() for x in sel.split(",")]:
                    m = re.search(r"(?<![-\w])color:\s*([^;]+);?", body)
                    if m:
                        last = m.group(1).strip()
            return last
        red = {"#e5252a", "#ff3b30"}
        self.assertIn(final_color(".tick.seen"), red)                    # chat-list preview + any other place
        self.assertIn(final_color(".msg.mine .tick.seen"), red)          # inside the blue bubble
        for sel in (".tick.sent", ".tick.delivered", ".msg.mine .tick.sent", ".msg.mine .tick.delivered"):
            self.assertNotIn(final_color(sel), red, sel)                 # grey, not red
        tick_rules = " ".join(b for sel, b in rules if "tick" in sel)
        for blue in ("#2f80ed", "#a8d8ff"):
            self.assertNotIn(blue, tick_rules.lower())
        js = open(os.path.join(self.proj, "static", "js", "chat.js"), encoding="utf-8").read()
        self.assertNotIn("two blue", js)

    def test_17_engine_client_in_jsdom(self):
        import os, shutil, subprocess, tempfile
        node = shutil.which("node")
        jsdom = next((p for p in (os.environ.get("NODE_PATH", ""), "/tmp/jsd/node_modules") if p and os.path.isdir(os.path.join(p, "jsdom"))), None)
        if not node or not jsdom:
            self.skipTest("node + jsdom are needed (npm install jsdom)")
        cid = self.convo()
        html = self.as_(self.ana).get("/chat/%d" % cid).get_data(as_text=True).replace('data-conv="%d"' % cid, 'data-conv="1"')
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
            f.write(html)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        r = subprocess.run([node, os.path.join(root, "tests", "js", "chat_engine.dom.test.js"), f.name], capture_output=True, text=True,
                           timeout=180, env=dict(os.environ, NODE_PATH=jsdom))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CHAT ENGINE DOM OK", r.stdout)

    # ------------------------------------------------------------------ cross-language fixture (used by the Go and Rust e2e tests)
    def test_18_write_tokens_for_the_go_and_rust_engines(self):
        import os
        out = os.environ.get("ENGINE_FIXTURE_OUT")
        if not out:
            self.skipTest("set ENGINE_FIXTURE_OUT to write the fixture")
        from backend.db.connection import get_db
        from backend.services import settings_service
        a, b, cy, cid = self.as_(self.ana), self.as_(self.bob), self.as_(self.cy), self.convo()
        m = self.send(a, cid, "fixture message")
        self.js(b, "get", "/api/chat/c/%d/messages" % cid)
        self.js(b, "post", "/api/chat/c/%d/seen" % cid, {"upto": m["id"]})
        ev = lambda cl, act: self.js(cl, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": act, "ids": [m["id"]]})[1]["data"]["events"][0]["token"]
        tok = lambda cl: cl.get("/api/chat/status-token").get_json()["data"]["token"]
        with mock.patch.object(self.config, "CHAT_PUSH_SENDER", "rust"), \
             mock.patch("backend.services.chat_service._wants_push", return_value=True):
            notify = self.send(a, cid, "needs push")
        fx = {"secret": SECRET, "ana": self.ana, "bob": self.bob, "cy": self.cy, "cid": cid, "mid": m["id"],
              "ana_status_public": tok(a), "bob_status": tok(b), "cy_status": tok(cy),
              "sent_event": m["engine"]["sent"], "delivered_event": ev(b, "delivered"), "seen_event": ev(b, "seen"),
              "notify_event": notify["engine"]["notify"], "notify_mid": notify["id"]}
        ro = self.app.test_client()
        with ro.session_transaction() as s:
            s.update(student_id=self.ana, student_name="Ana", student_class="TEN", sv=0, _csrf_token=CSRF,
                     impersonating=True, impersonation_started=datetime.now().isoformat(), is_teacher=True)
        fx["ana_status_readonly"] = tok(ro)
        with get_db() as conn:
            settings_service.update(conn, self.ana, {"chat_show_last_seen": False}); conn.commit()
        try:
            fx["ana_status_private"] = tok(a)
        finally:
            with get_db() as conn:
                settings_service.update(conn, self.ana, {"chat_show_last_seen": True}); conn.commit()
        with open(out, "w") as f:
            json.dump(fx, f)


if __name__ == "__main__":
    unittest.main()

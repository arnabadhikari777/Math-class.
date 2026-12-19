# -*- coding: utf-8 -*-
"""Phase 2.2: delivery-receipt acknowledgement + notification latency.

What runs here: the real browser code in jsdom (tests/js/chat_ack.dom.test.js), the Python side of the receipt pipeline against
SQLite (signed events only for states SQLite really stored, repeated / out-of-order asks), the one-sender-per-push rule, the secret-free
trace line, and static checks that GitHub Actions is only the retry helper. The Rust queue itself (first attempt not blocked by older
jobs, idempotent enqueue, retries) is tested in chat-status-engine/tests/rust/notifications.rs against a real MongoDB."""
import base64
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from datetime import datetime
from unittest import mock

from werkzeug.security import generate_password_hash

from appcase import AppCase, CSRF, ROOT

SECRET = "s3cret-" + "z" * 40
API = "https://chat-status-engine.vercel.app"


def claims(token):
    return json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "==="))


class AckPhase22(AppCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = sqlite3.connect(cls.db)
        ids = []
        for name in ("Mira", "Kabir"):
            ids.append(c.execute(
                "INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
                " VALUES (?,?,?,?,?,?,1,?,0,0)",
                (name, "TEN", "5", name.lower() + "@t.local", "1", generate_password_hash("StudentPass123"),
                 datetime.now().isoformat())).lastrowid)
        c.commit(); c.close()
        cls.mira, cls.kabir = ids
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

    def as_(self, sid):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s.update(student_id=sid, student_name="X", student_class="TEN", sv=0, _csrf_token=CSRF)
        return cl

    def js(self, cl, method, url, body=None):
        kw = {"headers": {"X-CSRFToken": CSRF}}
        if body is not None:
            kw["json"] = body
        r = getattr(cl, method)(url, **kw)
        return r.status_code, r.get_json()

    def convo(self):
        return self.js(self.as_(self.mira), "post", "/api/chat/start", {"student_id": self.kabir})[1]["data"]["conversation_id"]

    def send(self, cl, cid, text="hello"):
        st, d = self.js(cl, "post", "/api/chat/c/%d/messages" % cid, {"uuid": "u%s%d" % (time.time_ns(), cid), "body": text})
        self.assertEqual(st, 201, d)
        return d["data"]["message"]

    # ---------------------------------------------------------------- the browser code
    def test_01_browser_ack_logic_in_jsdom(self):
        node = shutil.which("node")
        jsdom = next((p for p in (os.environ.get("NODE_PATH", ""), "/tmp/jsd/node_modules") if p and os.path.isdir(os.path.join(p, "jsdom"))), None)
        if not node or not jsdom:
            self.skipTest("node + jsdom are needed (npm install jsdom)")
        cid = self.convo()
        html = self.as_(self.mira).get("/chat/%d" % cid).get_data(as_text=True).replace('data-conv="%d"' % cid, 'data-conv="1"')
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
            f.write(html)
        r = subprocess.run([node, os.path.join(ROOT, "tests", "js", "chat_ack.dom.test.js"), f.name], capture_output=True, text=True,
                           timeout=240, env=dict(os.environ, NODE_PATH=jsdom))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("CHAT ACK DOM OK", r.stdout)

    # ---------------------------------------------------------------- SQLite stays the single source of truth
    def test_02_events_wait_for_sqlite_then_appear_and_repeat_safely(self):
        a, b, cid = self.as_(self.mira), self.as_(self.kabir), self.convo()
        mid = self.send(a, cid)["id"]
        ask = lambda cl, act: self.js(cl, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": act, "ids": [mid]})[1]["data"]["events"]
        self.assertEqual(ask(b, "delivered"), [], "SQLite says 'sent': no event may exist yet (the browser must keep the id pending)")
        self.js(b, "get", "/api/chat/c/%d/messages" % cid)                 # recipient's app loads it -> SQLite 'delivered'
        first = ask(b, "delivered")
        self.assertEqual(len(first), 1)
        again = ask(b, "delivered")                                          # a retry gets a FRESH signed event for the same fact
        self.assertEqual(len(again), 1)
        c1, c2 = claims(first[0]["token"]), claims(again[0]["token"])
        self.assertEqual((c1["act"], c1["mid"], c1["cid"]), (c2["act"], c2["mid"], c2["cid"]))
        self.assertNotEqual(c1["jti"], c2["jti"])
        self.assertGreater(c2["exp"], int(time.time()))                      # a retry after expiry therefore always has a usable token

    def test_03_out_of_order_asks_never_invent_a_state(self):
        a, b, cid = self.as_(self.mira), self.as_(self.kabir), self.convo()
        mid = self.send(a, cid)["id"]
        ask = lambda cl, act: self.js(cl, "post", "/api/chat/c/%d/receipt-events" % cid, {"action": act, "ids": [mid]})[1]["data"]["events"]
        self.assertEqual(ask(b, "seen"), [], "a late/early 'seen' ask before SQLite has it gets nothing")
        self.js(b, "get", "/api/chat/c/%d/messages" % cid)
        self.js(b, "post", "/api/chat/c/%d/seen" % cid, {"upto": mid})
        self.assertEqual(len(ask(b, "seen")), 1)
        # 'seen' in SQLite also still allows the (lower) delivered event: the ENGINE refuses to go backwards, SQLite never lies
        self.assertEqual(len(ask(b, "delivered")), 1)
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT status FROM chat_messages WHERE id=?", (mid,)).fetchone()[0], "seen")
        self.js(b, "get", "/api/chat/c/%d/messages" % cid)                 # reloading never turns 'seen' back into 'delivered'
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT status FROM chat_messages WHERE id=?", (mid,)).fetchone()[0], "seen")

    # ---------------------------------------------------------------- one push sender, secret-free traces
    def test_04_python_and_rust_never_both_send_the_same_chat_push(self):
        a, cid = self.as_(self.mira), self.convo()
        with mock.patch("backend.services.chat_service.notify_student", return_value=True) as ns:
            m = self.send(a, cid, "one")
        self.assertTrue(ns.call_args.kwargs["push"], "python sender: python pushes")
        self.assertNotIn("notify", m["engine"], "...and the browser gets no notify event for Rust")
        with mock.patch.object(self.config, "CHAT_PUSH_SENDER", "rust"), \
             mock.patch("backend.services.chat_service.notify_student", return_value=True) as ns, \
             mock.patch("backend.services.chat_service._wants_push", return_value=True):
            m = self.send(a, cid, "two")
        self.assertFalse(ns.call_args.kwargs["push"], "rust sender: python must NOT push")
        self.assertIn("notify", m["engine"])
        self.assertEqual(claims(m["engine"]["notify"])["act"], "notify")

    def test_05_saved_trace_line_has_ids_and_numbers_only(self):
        a, cid = self.as_(self.mira), self.convo()
        with self.assertLogs("backend.services.chat_service", level="INFO") as cap:
            m = self.send(a, cid, "very private text 12345")
        line = [x for x in cap.output if "chat_push_trace" in x]
        self.assertEqual(len(line), 1)
        self.assertIn("stage=saved", line[0]); self.assertIn("mid=%d" % m["id"], line[0])
        for bad in ("very private", "12345", SECRET, m["engine"]["sent"], "Bearer", "eyJ"):
            self.assertNotIn(bad, line[0])

    # ---------------------------------------------------------------- GitHub Actions is only the retry helper
    def test_06_first_attempt_happens_in_enqueue_and_github_actions_only_retries(self):
        rust = open(os.path.join(ROOT, "chat-status-engine", "rust-engine", "src", "notifications.rs"), encoding="utf-8").read()
        enq = rust[rust.index("let ids = match enqueue("):]
        self.assertIn("run_due(&db, cfg, ids.len() as u32, Some(&ids))", enq.split("let extra")[0], "first attempt runs inside the enqueue request")
        self.assertLess(enq.index("Some(&ids)"), enq.index("PIGGYBACK_JOBS"), "retries come after the first attempt")
        self.assertIn("filter.insert(\"_id\"", rust, "the first attempt can only claim the NEW jobs (never an older overdue one)")
        wf = open(os.path.join(ROOT, ".github", "workflows", "notification-worker.yml"), encoding="utf-8").read()
        self.assertIn("retry helper", wf.lower())
        self.assertIn("NOT a real-time delivery system", wf)
        self.assertIn('cron: "*/5 * * * *"', wf)
        self.assertNotIn("enqueue", wf, "the workflow never creates notifications, it only calls /api/worker")
        self.assertIn("/api/worker", wf)

    def test_07_no_secret_names_in_browser_trace_code(self):
        js = open(os.path.join(ROOT, "static", "js", "chat.js"), encoding="utf-8").read()
        trace_fn = js[js.index("function trace("):js.index("function sharedRead")]
        for bad in ("Authorization", "token", "Bearer", "body"):
            self.assertNotIn(bad, trace_fn.replace("// Secret-free trace", ""), bad)


if __name__ == "__main__":
    unittest.main()

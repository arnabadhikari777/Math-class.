# -*- coding: utf-8 -*-
"""Phase 2: Chat Status Engine <-> Unpredictable Class integration.

What this file proves (everything runs here, no network, no MongoDB):
  * the old chat keeps working with CHAT_STATUS_ENABLED off AND on (two real students, real chat API, SQLite), and a tick never goes back
  * the browser timeout setting comes from .env, reaches the browser inside the status-token answer and contains no secret
  * .env.example has no repeated keys and ships the safe defaults
  * the GitHub Actions worker workflow: structure, secrets handling, and its shell script against a local mock worker
  * the Go / Rust / Python token contract (same claim names, same strict rules) and the vercel.json wiring (static reading)

What it can NOT prove: that the Go and Rust code compiles or runs (no Go / Rust toolchain in this environment), anything against a
real MongoDB Atlas, a real Vercel deployment, a real push service or an Android phone. See CHAT_STATUS_TEST_REPORT_BN.md."""
import json, os, re, shutil, sqlite3, subprocess, sys, tempfile, threading, time, unittest
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from werkzeug.security import generate_password_hash

from appcase import AppCase, CSRF, ROOT  # noqa: E402

SECRET = "s3cret-" + "y" * 40
API = "https://chat-status-engine.vercel.app"
ENGINE = os.path.join(ROOT, "chat-status-engine")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


class TwoUserChat(AppCase):
    """Old chat first: with the engine OFF, and with it ON, two students talk and the ticks behave."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = sqlite3.connect(cls.db)
        ids = []
        for name in ("Rina", "Tomal"):
            ids.append(c.execute(
                "INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
                " VALUES (?,?,?,?,?,?,1,?,0,0)",
                (name, "TEN", "7", name.lower() + "@t.local", "1", generate_password_hash("StudentPass123"),
                 datetime.now().isoformat())).lastrowid)
        c.commit(); c.close()
        cls.rina, cls.tomal = ids
        from backend import config
        cls.config = config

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

    def talk(self, tag):
        """Rina writes to Tomal; Tomal loads the chat and opens it. Returns (cid, message id, status after each step)."""
        a, b = self.as_(self.rina), self.as_(self.tomal)
        cid = self.js(a, "post", "/api/chat/start", {"student_id": self.tomal})[1]["data"]["conversation_id"]
        st, d = self.js(a, "post", "/api/chat/c/%d/messages" % cid, {"uuid": "p2%s%d" % (tag, time.time_ns()), "body": "hello " + tag})
        self.assertEqual(st, 201, d)
        mid = d["data"]["message"]["id"]
        steps = {"sent": self.q("SELECT status FROM chat_messages WHERE id=?", mid)[0]["status"]}
        self.js(b, "get", "/api/chat/c/%d/messages" % cid)                       # Tomal's app receives it
        steps["delivered"] = self.q("SELECT status FROM chat_messages WHERE id=?", mid)[0]["status"]
        self.js(b, "post", "/api/chat/c/%d/seen" % cid, {"upto": mid})           # Tomal opens it
        steps["seen"] = self.q("SELECT status FROM chat_messages WHERE id=?", mid)[0]["status"]
        # loading the chat again (a second device, a reload) must never pull "seen" back to "delivered"
        self.js(b, "get", "/api/chat/c/%d/messages" % cid)
        self.js(a, "get", "/api/chat/c/%d/messages" % cid)
        steps["after_reload"] = self.q("SELECT status FROM chat_messages WHERE id=?", mid)[0]["status"]
        return cid, mid, steps

    def test_engine_off_old_chat_works_and_ticks_only_go_forward(self):
        with mock.patch.object(self.config, "CHAT_STATUS_ENABLED", False):
            cid, mid, steps = self.talk("off")
            self.assertEqual(steps, {"sent": "sent", "delivered": "delivered", "seen": "seen", "after_reload": "seen"})
            st, d = self.js(self.as_(self.rina), "get", "/api/chat/status-token")
            self.assertEqual((st, d["data"]), (200, {"enabled": False}))            # nothing about the engine leaks
            m = self.js(self.as_(self.rina), "get", "/api/chat/c/%d/messages" % cid)[1]["data"]["messages"][-1]
            self.assertNotIn("engine", m)

    def test_engine_on_same_chat_plus_signed_events(self):
        patches = {"CHAT_STATUS_ENABLED": True, "CHAT_STATUS_API_URL": API, "CHAT_STATUS_JWT_SECRET": SECRET, "CHAT_PUSH_SENDER": "python"}
        with mock.patch.multiple(self.config, **patches):
            cid, mid, steps = self.talk("on")
            self.assertEqual(steps, {"sent": "sent", "delivered": "delivered", "seen": "seen", "after_reload": "seen"})
            st, d = self.js(self.as_(self.rina), "get", "/api/chat/status-token")
            self.assertTrue(d["data"]["enabled"])
            blob = json.dumps(d["data"])
            self.assertNotIn(SECRET, blob)                                           # the signing secret never reaches the browser
            self.assertNotIn("MONGO", blob.upper())
            self.assertEqual(d["data"]["api_url"], API)

    def test_a_broken_engine_setting_turns_only_the_engine_off(self):
        code = ("from backend import config as c;print(c.CHAT_STATUS_REQUESTED, c.CHAT_STATUS_ENABLED, "
                "bool(c.CHAT_STATUS_PROBLEMS))")
        env = dict(os.environ, CHAT_STATUS_ENABLED="1", CHAT_STATUS_API_URL="http://not-https.example/x", CHAT_STATUS_JWT_SECRET="short")
        out = subprocess.check_output([sys.executable, "-c", code], cwd=self.proj, env=env, text=True, stderr=subprocess.DEVNULL)
        self.assertEqual(out.split(), ["True", "False", "True"])
        env["CHAT_STATUS_ENABLED"] = "0"
        out = subprocess.check_output([sys.executable, "-c", code], cwd=self.proj, env=env, text=True, stderr=subprocess.DEVNULL)
        self.assertEqual(out.split(), ["False", "False", "False"])                   # =0: not even looked at


class BrowserTimeoutSetting(AppCase):
    def _value(self, **env):
        code = "from backend import config as c;print(c.CHAT_STATUS_REQUEST_TIMEOUT_SECONDS)"
        e = {k: v for k, v in os.environ.items() if k != "CHAT_STATUS_REQUEST_TIMEOUT_SECONDS"}
        e.update(env)
        return int(subprocess.check_output([sys.executable, "-c", code], cwd=self.proj, env=e, text=True, stderr=subprocess.DEVNULL).split()[-1])

    def test_default_override_and_bad_values(self):
        self.assertEqual(self._value(), 8)
        self.assertEqual(self._value(CHAT_STATUS_REQUEST_TIMEOUT_SECONDS="12"), 12)
        for bad in ("abc", "0", "1", "31", "-4"):
            self.assertEqual(self._value(CHAT_STATUS_REQUEST_TIMEOUT_SECONDS=bad), 8, bad)

    def test_reaches_the_browser_only_through_public_config(self):
        from backend import config
        from backend.services import chat_status_token as t
        with mock.patch.multiple(config, CHAT_STATUS_ENABLED=True, CHAT_STATUS_API_URL=API, CHAT_STATUS_JWT_SECRET=SECRET,
                                 CHAT_STATUS_REQUEST_TIMEOUT_SECONDS=11):
            pub = t.public_config()
        self.assertEqual(pub["request_timeout_seconds"], 11)
        self.assertNotIn(SECRET, json.dumps(pub))
        with mock.patch.object(config, "CHAT_STATUS_ENABLED", False):
            self.assertEqual(t.public_config(), {"enabled": False})

    def test_chat_js_uses_it(self):
        js = read("static", "js", "chat.js")
        self.assertIn("request_timeout_seconds", js)
        self.assertIn("AbortController", js)


class EnvExample(unittest.TestCase):
    def test_no_key_is_repeated_and_defaults_are_safe(self):
        for rel in (".env.example", os.path.join("chat-status-engine", ".env.example")):
            seen = {}
            for i, line in enumerate(read(rel).splitlines(), 1):
                m = re.match(r"^([A-Z][A-Z0-9_]*)=", line)
                if m:
                    self.assertNotIn(m.group(1), seen, "%s: %s repeated on lines %s and %d (a later empty line would blank the first)" % (rel, m.group(1), seen.get(m.group(1)), i))
                    seen[m.group(1)] = i
        main = read(".env.example")
        self.assertRegex(main, r"(?m)^CHAT_STATUS_ENABLED=0\b")                       # engine off by default
        self.assertRegex(main, r"(?m)^ANNOUNCEMENT_PUSH_TTL_SECONDS=259200\b")         # 3 days, untouched
        self.assertIn("CHAT_STATUS_REQUEST_TIMEOUT_SECONDS", main)
        eng = read("chat-status-engine", ".env.example")
        self.assertRegex(eng, r"(?m)^CHAT_NOTIFICATION_ENABLED=false\b")                # Rust push sender off by default
        self.assertNotRegex(main, r"(?m)^CHAT_PUSH_SENDER=rust")


class WorkerWorkflow(unittest.TestCase):
    PATHS = (os.path.join(".github", "workflows", "notification-worker.yml"),
             os.path.join("chat-status-engine", ".github", "workflows", "notification-worker.yml"))

    def test_both_copies_are_identical_and_safe(self):
        self.assertEqual(read(self.PATHS[0]), read(self.PATHS[1]))
        y = read(self.PATHS[0])
        self.assertIn('cron: "*/5 * * * *"', y)
        self.assertIn("secrets.CHAT_ENGINE_URL", y)
        self.assertIn("secrets.CHAT_WORKER_SECRET", y)
        self.assertIn("permissions: {}", y)                                           # no repository access
        self.assertIn("concurrency:", y)
        self.assertIn("timeout-minutes", y)
        self.assertIn("BEST-EFFORT", y)
        self.assertNotRegex(y, r"curl[^\n]*Bearer \$SECRET")                            # the secret is not on the command line

    def _script(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is needed to read the workflow")
        d = yaml.safe_load(read(self.PATHS[0]))
        return d["jobs"]["retry"]["steps"][0]["run"]

    def _run(self, script, env, mode="active", allow_http=True):
        if not (shutil.which("bash") and shutil.which("curl")):
            self.skipTest("bash and curl are needed")
        if allow_http:                                   # the real script refuses http://; the test server is http://127.0.0.1
            script = script.replace("https://*) ;;", "https://*|http://127.0.0.1:*) ;;")
        good = "k" * 40

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer " + good:
                    return self.out(401, {"ok": False, "error": "unauthenticated"})
                if mode == "500":
                    return self.out(500, {"ok": False})
                if mode == "inactive":
                    return self.out(200, {"ok": True, "data": {"active": False, "reason": "chat notifications or retry are switched off", "processed": 0}})
                return self.out(200, {"ok": True, "data": {"active": True, "processed": 5, "sent": 3, "retried": 1, "failed": 1,
                                                           "skipped": 0, "expired": 0, "gone": 0}})

            def out(self, code, obj):
                raw = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(raw)

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            e = dict(os.environ, URL=env.get("URL", "http://127.0.0.1:%d/" % srv.server_port), SECRET=env.get("SECRET", good))
            return subprocess.run(["bash", "-c", script], env=e, capture_output=True, text=True, timeout=90)
        finally:
            srv.shutdown(); srv.server_close()

    def test_script_runs_the_worker_and_reports(self):
        r = self._run(self._script(), {})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("processed=5, sent=3, retried=1, failed=1", r.stdout)
        self.assertIn("::warning::", r.stdout)                                          # a permanent failure is flagged, not hidden
        self.assertNotIn("k" * 40, r.stdout + r.stderr)                                 # the secret is never printed

    def test_script_is_calm_while_notifications_are_off(self):
        r = self._run(self._script(), {}, mode="inactive")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("::notice::Worker is inactive", r.stdout)

    def test_script_fails_loudly_on_bad_secret_or_server_error(self):
        wrong = self._run(self._script(), {"SECRET": "z" * 40})
        self.assertEqual(wrong.returncode, 1)
        self.assertIn("refused the secret", wrong.stdout)
        err = self._run(self._script(), {}, mode="500")
        self.assertEqual(err.returncode, 1)
        self.assertIn("did not answer successfully", err.stdout)

    def test_script_never_calls_without_authentication_or_over_http(self):
        s = self._script()
        for env, text in (({"URL": "", "SECRET": ""}, "must both be set"), ({"URL": "http://example.com", "SECRET": "k" * 40}, "must start with https://"),
                          ({"URL": "https://example.com", "SECRET": "short"}, "shorter than 32")):
            r = self._run(s, env, allow_http=False)
            self.assertEqual(r.returncode, 1, env)
            self.assertIn(text, r.stdout)


class EngineContractAndWiring(unittest.TestCase):
    """Static reading only: this is NOT a compile or a run of the Go / Rust code."""

    def test_the_three_languages_agree_on_the_token_claims(self):
        go = read("chat-status-engine", "go-engine", "auth", "jwt.go")
        rs = read("chat-status-engine", "rust-engine", "src", "auth.rs")
        py = read("backend", "services", "chat_status_token.py")
        for claim in ("sid", "typ", "ro"):
            self.assertIn('"%s"' % claim, py + go)
            self.assertRegex(go + rs, r"\b%s\b" % claim)
        for claim in ("iss", "aud", "exp"):                                              # strict registered claims
            self.assertIn('"%s"' % claim, py)
        self.assertIn("HS256", go); self.assertIn("HS256", rs); self.assertIn("HS256", py)
        self.assertIn('"status"', go); self.assertIn('"event"', go)
        self.assertRegex(rs, r"want_type")
        self.assertIn('"pls"', py); self.assertIn("json:\"pls\"", go)                     # last-seen privacy claim
        self.assertIn('"peers"', py); self.assertIn("json:\"peers", go)
        for claim in ("act", "mid", "cid", "snd", "rcp", "jti"):                         # event token: Python writes, Rust reads
            self.assertIn('"%s"' % claim, py, claim)
            self.assertRegex(rs, r"pub %s:" % claim)

    def test_tokens_go_in_the_header_never_the_url(self):
        self.assertNotIn("URL.Query", read("chat-status-engine", "go-engine", "auth", "jwt.go"))
        self.assertNotRegex(read("static", "js", "chat.js"), r"\?token=")

    def test_vercel_json_points_at_real_files(self):
        v = json.loads(read("chat-status-engine", "vercel.json"))
        for src_glob in v["functions"]:
            self.assertTrue(src_glob.startswith("api/"))
        for rw in v["rewrites"]:
            dest = rw["destination"].lstrip("/")
            ok = os.path.isdir(os.path.join(ENGINE, dest)) or os.path.exists(os.path.join(ENGINE, dest + ".rs")) or \
                os.path.exists(os.path.join(ENGINE, dest, "index.go"))
            self.assertTrue(ok, rw)
        self.assertIn({"source": "/api/worker", "destination": "/api/rust/worker"}, v["rewrites"])
        self.assertEqual([c["path"] for c in v["crons"]], ["/api/worker"])
        cargo = read("chat-status-engine", "Cargo.toml")
        for m in re.finditer(r'path = "(api/rust/[a-z]+\.rs)"', cargo):
            self.assertTrue(os.path.exists(os.path.join(ENGINE, m.group(1))), m.group(1))
        self.assertTrue(os.path.exists(os.path.join(ENGINE, "Cargo.lock")))
        self.assertTrue(os.path.exists(os.path.join(ENGINE, "go.sum")))

    def test_notification_sender_is_off_and_python_push_is_the_default(self):
        cfg = read("chat-status-engine", "rust-engine", "src", "config.rs")
        self.assertRegex(cfg, r'b\("CHAT_NOTIFICATION_ENABLED", false')
        from backend import config
        self.assertEqual(config.CHAT_PUSH_SENDER, "python")
        self.assertEqual(config.ANNOUNCEMENT_PUSH_TTL_SECONDS, 259200)                    # teacher announcement TTL untouched (3 days)


if __name__ == "__main__":
    unittest.main()

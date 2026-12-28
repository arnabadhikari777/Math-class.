"""One-way camera: permission, approval, authorization, revocation and expiry."""
import base64, json, os, sqlite3, unittest
from datetime import datetime

from appcase import AppCase, CSRF  # noqa: E402


class CameraTest(AppCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        os.environ["CAMERA_ENGINE_URL"] = "http://localhost:8099"
        os.environ["CAMERA_HMAC_SECRET"] = "k" * 40
        c = sqlite3.connect(cls.db)
        ids = [c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
                         " VALUES (?,'TEN',?,?,'1','x',1,?,0,0)", (n, n, n + "@t.local", datetime.now().isoformat())).lastrowid
               for n in ("Amit", "Rupam", "Mallory")]
        cls.amit, cls.rupam, cls.mallory = ids
        low, high = sorted(ids[:2])
        now = datetime.now().isoformat()
        cls.cid = c.execute("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)",
                            (low, high, now, now)).lastrowid
        c.commit(); c.close()

    def setUp(self):
        c = sqlite3.connect(self.db)
        c.execute("DELETE FROM camera_sessions"); c.execute("DELETE FROM camera_grants"); c.execute("DELETE FROM rate_limit_hits")
        c.commit(); c.close()

    def who(self, sid):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s.update(student_id=sid, student_name="x", student_class="TEN", sv=0, _csrf_token=CSRF)
        return cl

    def send(self, cl, url, body=None):
        return cl.post("/api/camera/" + url, json=body or {}, headers={"X-CSRFToken": CSRF})

    def grant(self):
        self.post(self.teacher(), "/teacher/camera", {"viewer": self.amit, "owner": self.rupam, "minutes": "5"})

    def state(self, cl, extra=""):
        return cl.get("/api/camera/state?cid=%d%s" % (self.cid, extra)).get_json()["data"]

    def test_flow_authorization_revoke(self):
        a, r, m = self.who(self.amit), self.who(self.rupam), self.who(self.mallory)
        self.assertFalse(self.state(a)["can_view"])
        self.grant()
        self.assertTrue(self.state(a)["can_view"])
        self.assertFalse(self.state(r)["can_view"])
        self.assertEqual(self.send(r, "request", {"cid": self.cid}).status_code, 403)
        self.assertEqual(self.send(m, "request", {"cid": self.cid}).status_code, 404)
        sid = self.send(a, "request", {"cid": self.cid}).get_json()["data"]["id"]
        self.assertEqual(self.state(r)["incoming"]["id"], sid)
        self.assertEqual(self.send(a, sid + "/token").status_code, 410)      # not approved yet
        self.assertEqual(self.send(a, sid + "/allow").status_code, 410)      # viewer cannot self-approve
        self.assertEqual(self.send(r, sid + "/allow").status_code, 200)
        claims = [json.loads(base64.urlsafe_b64decode(self.send(c, sid + "/token").get_json()["data"]["token"].split(".")[0] + "=="))
                  for c in (r, a)]
        self.assertEqual([c["role"] for c in claims], ["caller", "callee"])
        self.assertEqual(self.send(m, sid + "/token").status_code, 410)
        gid = self.q("SELECT id FROM camera_grants")[0]["id"]
        self.post(self.teacher(), "/teacher/camera", {"revoke": gid})
        self.assertEqual(self.send(a, sid + "/token").status_code, 410)
        self.assertEqual(self.state(a, "&sid=" + sid)["session"]["status"], "revoked")

    def test_deny_expiry_and_teacher_only(self):
        a, r = self.who(self.amit), self.who(self.rupam)
        self.post(a, "/teacher/camera", {"viewer": self.amit, "owner": self.rupam, "minutes": "5"})
        self.assertEqual(len(self.q("SELECT * FROM camera_grants")), 0)
        self.grant()
        sid = self.send(a, "request", {"cid": self.cid}).get_json()["data"]["id"]
        self.send(r, sid + "/deny")
        self.assertEqual(self.send(a, sid + "/token").status_code, 410)
        c = sqlite3.connect(self.db); c.execute("UPDATE camera_grants SET expires_at=1"); c.commit(); c.close()
        self.assertEqual(self.send(a, "request", {"cid": self.cid}).status_code, 403)

    # ---- audio + video, consent text data, engine revocation ------------------------------------------------------
    def _capture(self):
        from backend.services import camera_service as cam
        calls = []
        self._orig = cam._post
        cam._post = lambda url, body, headers, timeout: calls.append((url, json.loads(body), headers)) or 200
        self.addCleanup(lambda: setattr(cam, "_post", self._orig))
        return calls

    def _approved(self):
        a, r = self.who(self.amit), self.who(self.rupam)
        self.grant()
        sid = self.send(a, "request", {"cid": self.cid}).get_json()["data"]["id"]
        self.assertEqual(self.send(r, sid + "/allow").status_code, 200)
        return a, r, sid

    def test_request_tells_the_owner_it_is_audio_and_video(self):
        a, r = self.who(self.amit), self.who(self.rupam)
        self.grant()
        self.send(a, "request", {"cid": self.cid})
        inc = self.state(r)["incoming"]
        self.assertEqual(inc["media"], "audio+video")
        self.assertEqual(inc["peer_name"], "Amit")

    def test_teacher_revoke_and_stop_cut_the_engine_session(self):
        import hashlib, hmac
        calls = self._capture()
        a, r, sid = self._approved()
        gid = self.q("SELECT id FROM camera_grants")[0]["id"]
        self.post(self.teacher(), "/teacher/camera", {"revoke": gid})
        self.assertEqual(len(calls), 1)
        url, body, headers = calls[0]
        self.assertEqual((url, body["call_id"], body["reason"]), ("http://localhost:8099/revoke", sid, "teacher_revoked"))
        sig = hmac.new(b"k" * 40, b"revoke\n" + json.dumps(body, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()
        self.assertEqual(headers["X-Camera-Signature"], sig)
        # a viewer pressing Stop also ends it; stopping twice does not call the engine twice
        self.grant()
        sid2 = self.send(a, "request", {"cid": self.cid}).get_json()["data"]["id"]
        self.send(r, sid2 + "/allow")
        del calls[:]
        self.assertEqual(self.send(a, sid2 + "/end").status_code, 200)
        self.send(a, sid2 + "/end")
        self.assertEqual([c[1]["reason"] for c in calls], ["stopped"])
        self.assertEqual(self.send(r, sid2 + "/token").status_code, 410)

    def test_unreachable_engine_never_blocks_revocation(self):
        from backend.services import camera_service as cam
        orig = cam._post
        def boom(*a, **k): raise OSError("unreachable")
        cam._post = boom
        self.addCleanup(lambda: setattr(cam, "_post", orig))
        a, r, sid = self._approved()
        gid = self.q("SELECT id FROM camera_grants")[0]["id"]
        self.post(self.teacher(), "/teacher/camera", {"revoke": gid})
        self.assertEqual(self.send(a, sid + "/token").status_code, 410)
        self.assertEqual(self.q("SELECT status FROM camera_sessions")[0]["status"], "revoked")

    def test_owner_cannot_be_forced_and_only_the_owner_allows(self):
        a, r, m = self.who(self.amit), self.who(self.rupam), self.who(self.mallory)
        self.grant()
        sid = self.send(a, "request", {"cid": self.cid}).get_json()["data"]["id"]
        for who in (a, m):
            self.assertEqual(self.send(who, sid + "/allow").status_code, 410)
        self.assertEqual(self.send(r, sid + "/deny").status_code, 200)
        self.assertEqual(self.send(r, sid + "/allow").status_code, 410)       # a denied request cannot be revived
        self.assertEqual(self.send(a, sid + "/token").status_code, 410)

    def test_session_length_is_bounded_and_token_carries_it(self):
        os.environ["CAMERA_SESSION_MINUTES"] = "9999"
        self.addCleanup(lambda: os.environ.pop("CAMERA_SESSION_MINUTES", None))
        a, r, sid = self._approved()
        claims = json.loads(base64.urlsafe_b64decode(self.send(r, sid + "/token").get_json()["data"]["token"].split(".")[0] + "=="))
        self.assertLessEqual(claims["until"] - claims["iat"], 3600)
        self.assertEqual(claims["type"], "camera")

    def test_microphone_policy_only_on_chat_pages(self):
        r = self.who(self.rupam)
        chat = r.get("/chat").headers["Permissions-Policy"]
        self.assertIn("camera=(self)", chat); self.assertIn("microphone=(self)", chat)
        other = r.get("/api/camera/state").headers["Permissions-Policy"]
        self.assertIn("camera=()", other); self.assertIn("microphone=()", other)

    # ---- regressions found in the final audit ----------------------------------------------------------------
    def _approved_pair(self):
        a, r = self.who(self.amit), self.who(self.rupam)
        self.grant()
        sid = self.send(a, "request", {"cid": self.cid}).get_json()["data"]["id"]
        self.assertEqual(self.send(r, sid + "/allow").status_code, 200)
        return a, r, sid

    def _flag(self, student, column, value):
        c = sqlite3.connect(self.db)
        c.execute("UPDATE students SET %s=? WHERE id=?" % column, (value, student)); c.commit(); c.close()

    def test_blocked_or_archived_student_loses_the_live_session(self):
        for column in ("is_blocked", "is_archived"):
            self.setUp()
            a, _, sid = self._approved_pair()
            self._flag(self.rupam, column, 1)
            self.addCleanup(self._flag, self.rupam, column, 0)
            self.assertEqual(self.send(a, sid + "/token").status_code, 410)
            self.assertEqual(self.state(a, "&sid=" + sid)["session"]["status"], "revoked")
            self.assertFalse(self.state(a)["can_view"])
            self._flag(self.rupam, column, 0)

    def test_blocked_student_cannot_be_granted(self):
        self._flag(self.mallory, "is_blocked", 1)
        self.addCleanup(self._flag, self.mallory, "is_blocked", 0)
        self.post(self.teacher(), "/teacher/camera", {"viewer": self.amit, "owner": self.mallory, "minutes": "5"})
        self.assertEqual(len(self.q("SELECT * FROM camera_grants")), 0)

    def test_engine_url_forms_and_csp_follow_the_environment(self):
        from backend.services import camera_service as cam
        self.addCleanup(os.environ.__setitem__, "CAMERA_ENGINE_URL", "http://localhost:8099")
        for raw, want in (("https://x.example", "https://x.example"), ("wss://x.example/ws", "https://x.example"),
                          ("x.example/", "https://x.example"), ("ws://localhost:8099", "http://localhost:8099"),
                          ("ftp://x.example", ""), ("https://x.example;script-src *", ""), ("https://u:p@x.example", ""), ("", "")):
            os.environ["CAMERA_ENGINE_URL"] = raw
            self.assertEqual(cam.engine_url(), want, raw)
        for host in ("first.example", "second.example"):
            os.environ["CAMERA_ENGINE_URL"] = "wss://" + host
            csp = self.who(self.amit).get("/chat").headers["Content-Security-Policy"]
            self.assertIn("https://%s wss://%s" % (host, host), csp)

    def test_secret_whitespace_is_ignored_like_the_engine_does(self):
        from backend.services import camera_service as cam
        self.addCleanup(os.environ.__setitem__, "CAMERA_HMAC_SECRET", "k" * 40)
        os.environ["CAMERA_HMAC_SECRET"] = "  " + "k" * 40 + " \n"
        self.assertEqual(cam._secret(), b"k" * 40)


if __name__ == "__main__":
    unittest.main()

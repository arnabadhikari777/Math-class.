# -*- coding: utf-8 -*-
"""Google Meet live classes. Google is replaced by a fake: these tests never contact Google."""
import unittest
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlparse

import requests
from cryptography.fernet import Fernet

from appcase import AppCase, CSRF


class Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}
        self.content = b"x" if body is not None else b""

    def json(self):
        return self._body


SCOPE = "https://www.googleapis.com/auth/meetings.space.created"


class LiveClasses(AppCase):
    def setUp(self):
        from backend import config
        from backend.services import google_meet
        from backend.utils.timeutil import now_ist
        self.config, self.gm, self.now = config, google_meet, now_ist
        for name, value in {"GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "very-secret",
                            "GOOGLE_REDIRECT_URI": "https://x.test/teacher/google/callback",
                            "GOOGLE_TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
                            "GOOGLE_MEET_MOCK": False, "LIVE_CLASS_JOIN_EARLY_MINUTES": 5}.items():
            p = mock.patch.object(config, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.tokens = mock.Mock(return_value=Resp(200, {
            "access_token": "ACCESS-1", "refresh_token": "REFRESH-1", "expires_in": 3600,
            "scope": "openid " + SCOPE}))
        self.n = 0

        def api(method, url, **kw):
            if method == "POST" and url.endswith("/spaces"):
                self.n += 1
                return Resp(200, {"name": "spaces/S%d" % self.n, "meetingCode": "abc-defg-hij",
                                  "meetingUri": "https://meet.google.com/aaa-bbbb-cc%d" % self.n})
            return Resp(200, {})
        self.api = mock.Mock(side_effect=api)
        for target, fake in (("post", self.tokens), ("request", self.api)):
            p = mock.patch.object(self.gm.requests, target, fake)
            p.start()
            self.addCleanup(p.stop)
        self.sql("DELETE FROM live_classes")
        self.sql("DELETE FROM google_oauth")
        self.sql("DELETE FROM rate_limit_hits")

    def sql(self, sql, *args):
        from backend.db.connection import get_db
        with get_db() as conn:
            conn.execute(sql, args)

    # ---------------------------------------------------------------- helpers
    def connect(self):
        t = self.teacher()
        r = self.post(t, "/teacher/google/connect")
        query = parse_qs(urlparse(r.headers["Location"]).query)
        r2 = t.get("/teacher/google/callback?code=CODE&state=" + query["state"][0])
        self.assertEqual(r2.status_code, 302)
        return t, query

    def form(self, minutes=60, key="k" * 32, **extra):
        start = self.now() + timedelta(minutes=minutes)
        data = {"title": "Quadratics", "class_name": "TEN", "subject": "Algebra", "duration": "60",
                "date": start.strftime("%Y-%m-%d"), "time": start.strftime("%H:%M"), "request_key": key}
        data.update(extra)
        return data

    def create(self, t, **kw):
        return self.post(t, "/teacher/live-classes/create", self.form(**kw))

    def rows(self):
        return self.q("SELECT * FROM live_classes ORDER BY id")

    def shift(self, cid, minutes):
        """Move a class so that it starts ``minutes`` from now."""
        s = self.now() + timedelta(minutes=minutes)
        self.sql("UPDATE live_classes SET start_at=?, end_at=? WHERE id=?",
                 s.isoformat(timespec="seconds"), (s + timedelta(minutes=60)).isoformat(timespec="seconds"), cid)

    def made(self):
        t, _ = self.connect()
        self.create(t)
        return t, self.rows()[0]["id"]

    # ---------------------------------------------------------------- OAuth
    def test_connect_uses_state_pkce_offline_and_encrypts_tokens(self):
        t, query = self.connect()
        self.assertEqual(query["access_type"], ["offline"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertIn(SCOPE, query["scope"][0])
        row = self.q("SELECT * FROM google_oauth")[0]
        self.assertNotIn("REFRESH-1", row["refresh_token_enc"])
        self.assertNotIn("ACCESS-1", row["access_token_enc"])
        page = t.get("/teacher/live-classes").get_data(as_text=True)
        self.assertIn("Google connected", page)
        for secret in ("very-secret", "REFRESH-1", "ACCESS-1"):
            self.assertNotIn(secret, page)

    def test_callback_rejects_wrong_or_reused_state(self):
        t = self.teacher()
        self.post(t, "/teacher/google/connect")
        t.get("/teacher/google/callback?code=CODE&state=wrong")
        t.get("/teacher/google/callback?code=CODE&state=wrong")
        self.tokens.assert_not_called()
        self.assertEqual(self.q("SELECT * FROM google_oauth"), [])

    def test_callback_and_connect_need_teacher_and_csrf(self):
        anon = self.app.test_client()
        self.assertIn("/teacher/login", anon.get("/teacher/google/callback?code=a&state=b").headers["Location"])
        self.assertIn("/teacher/login", self.student().get("/teacher/live-classes").headers["Location"])
        self.teacher().post("/teacher/google/connect", data={})
        self.tokens.assert_not_called()

    def test_missing_scope_is_not_saved(self):
        self.tokens.return_value = Resp(200, {"access_token": "a", "refresh_token": "r", "scope": "openid"})
        self.connect()
        self.assertEqual(self.q("SELECT * FROM google_oauth"), [])

    def test_expired_access_token_is_refreshed(self):
        t, _ = self.connect()
        self.sql("UPDATE google_oauth SET access_expires_at=0")
        self.tokens.return_value = Resp(200, {"access_token": "ACCESS-2", "expires_in": 3600})
        self.create(t)
        self.assertEqual(self.api.call_args.kwargs["headers"]["Authorization"], "Bearer ACCESS-2")
        self.assertEqual(len(self.rows()), 1)

    def test_revoked_refresh_token_asks_to_reconnect(self):
        t, _ = self.connect()
        self.sql("UPDATE google_oauth SET access_expires_at=0")
        self.tokens.return_value = Resp(400, {"error": "invalid_grant"})
        self.create(t)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.gm.status()["state"], "reauth")

    def test_invalid_client_and_not_connected(self):
        t = self.teacher()
        self.create(t)
        self.assertEqual(self.rows(), [])
        self.tokens.return_value = Resp(401, {"error": "invalid_client"})
        self.connect()
        self.assertEqual(self.q("SELECT * FROM google_oauth"), [])

    def test_disconnect_revokes_and_deletes(self):
        t, _ = self.connect()
        self.post(t, "/teacher/google/disconnect")
        self.assertEqual(self.tokens.call_args.args[0], self.gm.REVOKE_URL)
        self.assertEqual(self.q("SELECT * FROM google_oauth"), [])

    # ---------------------------------------------------------------- creation
    def test_create_stores_the_space_with_safe_access_type(self):
        self.made()
        row = self.rows()[0]
        self.assertEqual((row["space_name"], row["status"], row["teacher_id"], row["duration_minutes"]),
                         ("spaces/S1", "scheduled", "teacher", 60))
        self.assertTrue(row["start_at"].endswith("+05:30"))
        self.assertEqual(self.api.call_args.kwargs["json"], {"config": {"accessType": "TRUSTED"}})

    def test_duplicate_submit_makes_one_meet(self):
        t, _ = self.connect()
        self.create(t)
        self.create(t)
        self.create(t, key="z" * 32)
        self.assertEqual((len(self.rows()), self.n), (1, 1))

    def test_failures_leave_no_class_and_retry_works(self):
        t, _ = self.connect()
        for failure in (requests.Timeout(), requests.ConnectionError(), Resp(503, {}), Resp(403, {}),
                        Resp(429, {}), Resp(200, {"name": "spaces/x"})):
            with mock.patch.object(self.gm.requests, "request", side_effect=[failure]):
                self.assertEqual(self.create(t).status_code, 200)
            self.assertEqual(self.rows(), [], failure)
        self.create(t)
        self.assertEqual(len(self.rows()), 1)

    def test_bad_input_never_calls_google(self):
        t, _ = self.connect()
        for bad in ({"minutes": -500}, {"duration": "5"}, {"title": ""}, {"class_name": "nope"}, {"key": "short"}):
            self.create(t, **bad)
        self.api.assert_not_called()

    # ---------------------------------------------------------------- student access
    def test_join_is_locked_until_the_window_and_link_is_hidden(self):
        _, cid = self.made()
        s = self.student()
        page = s.get("/live-classes").get_data(as_text=True)
        self.assertIn("Quadratics", page)
        self.assertIn("disabled", page)
        self.assertNotIn("meet.google.com", page)
        self.assertNotIn("meet.google.com", s.get("/student/dashboard", follow_redirects=True).get_data(as_text=True))
        self.assertNotIn("meet.google.com", s.get("/live-classes/%d/join" % cid).headers["Location"])
        self.shift(cid, 4)
        self.assertEqual(s.get("/live-classes/%d/join" % cid).headers["Location"],
                         "https://meet.google.com/aaa-bbbb-cc1")
        self.assertNotIn("meet.google.com", s.get("/live-classes").get_data(as_text=True))

    def test_other_class_unverified_and_anonymous_are_refused(self):
        _, cid = self.made()
        self.shift(cid, 0)
        url = "/live-classes/%d/join" % cid
        self.sql("UPDATE live_classes SET class_name='NINE'")
        self.assertEqual(self.student().get(url).status_code, 404)
        self.assertNotIn("Quadratics", self.student().get("/live-classes").get_data(as_text=True))
        self.sql("UPDATE live_classes SET class_name=''")
        self.assertEqual(self.student().get(url).status_code, 302)
        self.sql("UPDATE students SET is_verified=0")
        try:
            self.assertEqual(self.student().get(url).status_code, 404)
        finally:
            self.sql("UPDATE students SET is_verified=1")
        self.assertIn("/login", self.app.test_client().get(url).headers["Location"])

    # ---------------------------------------------------------------- timing / management
    def test_completed_after_sixty_minutes(self):
        t, cid = self.made()
        self.shift(cid, -61)
        t.get("/teacher/live-classes")
        self.assertEqual(self.rows()[0]["status"], "completed")
        self.assertNotIn("meet.google.com", self.student().get("/live-classes/%d/join" % cid).headers["Location"])

    def test_reschedule_keeps_the_meet(self):
        t, cid = self.made()
        self.post(t, "/teacher/live-classes/%d/edit" % cid, self.form(minutes=3000, title="Moved", duration="45"))
        row = self.rows()[0]
        self.assertEqual((row["title"], row["duration_minutes"], row["space_name"], self.n),
                         ("Moved", 45, "spaces/S1", 1))

    def test_cancel_ends_and_restricts(self):
        t, cid = self.made()
        self.api.reset_mock()
        self.post(t, "/teacher/live-classes/%d/cancel" % cid)
        self.assertEqual(self.rows()[0]["status"], "cancelled")
        self.assertEqual([c.args[0] for c in self.api.call_args_list], ["POST", "PATCH"])
        self.assertTrue(self.api.call_args_list[0].args[1].endswith("spaces/S1:endActiveConference"))
        self.shift(cid, 0)
        self.assertNotIn("meet.google.com", self.student().get("/live-classes/%d/join" % cid).headers["Location"])

    def test_end_early_and_honest_warning_when_google_fails(self):
        t, cid = self.made()
        self.shift(cid, -10)
        with mock.patch.object(self.gm.requests, "request", side_effect=[requests.Timeout()]):
            page = self.post(t, "/teacher/live-classes/%d/end" % cid, follow_redirects=True).get_data(as_text=True)
        self.assertIn("may still be running", page)
        self.assertEqual(self.rows()[0]["status"], "completed")

    def test_students_cannot_manage(self):
        _, cid = self.made()
        for action in ("edit", "cancel", "end", "meet-status"):
            self.post(self.student(), "/teacher/live-classes/%d/%s" % (cid, action))
        self.assertEqual(self.rows()[0]["status"], "scheduled")

    def test_rate_limit_returns_to_the_list(self):
        t = self.teacher()
        for _ in range(11):
            r = self.post(t, "/teacher/google/connect")
        self.assertTrue(r.headers["Location"].endswith("/teacher/live-classes"))

    def test_pages_render(self):
        t, cid = self.made()
        self.assertEqual(t.get("/teacher/live-classes/%d" % cid).status_code, 200)
        self.assertIn("Live Classroom", t.get("/teacher/dashboard").get_data(as_text=True))
        self.assertIn("accounts.google.com", t.get("/teacher/live-classes").headers["Content-Security-Policy"])

    def test_mock_mode_is_labelled_and_never_redirects_to_google(self):
        with mock.patch.object(self.config, "GOOGLE_MEET_MOCK", True):
            t = self.teacher()
            self.create(t, minutes=1)
            cid = self.rows()[0]["id"]
            self.assertIn("TEST MODE", t.get("/teacher/live-classes").get_data(as_text=True))
            r = self.student().get("/live-classes/%d/join" % cid)
            self.assertTrue(r.headers["Location"].endswith("/live-classes"))
        self.api.assert_not_called()
        self.assertNotIn("Join Live Class</a>", self.student().get("/live-classes").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()

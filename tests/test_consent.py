import sqlite3, unittest
from backend.services import consent


class Ledger(unittest.TestCase):
    def test_default_grant_withdraw(self):
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE consent_events (id INTEGER PRIMARY KEY, student_id, kind, granted, version, created_at)")
        self.assertFalse(consent.active(c, 1, "terms"))
        consent.record(c, 1, "terms", True)
        self.assertTrue(consent.active(c, 1, "terms"))
        consent.record(c, 1, "terms", False)
        self.assertFalse(consent.active(c, 1, "terms"))


from tests.appcase import AppCase


class Pages(AppCase):
    def test_policy_pages_open(self):
        client = self.app.test_client()
        for url in ("/terms", "/privacy"):
            self.assertEqual(client.get(url).status_code, 200)

    def test_register_requires_terms(self):
        client = self.app.test_client()
        import re
        CSRF = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/register").get_data(as_text=True)).group(1)
        r = client.post("/register", data={"csrf_token": CSRF, "name": "No Terms", "class_name": "TEN",
                                           "email": "nt@t.local", "password": "StudentPass123"},
                        headers={"X-CSRFToken": CSRF})
        with client.session_transaction() as s:
            flashes = str(s.get("_flashes"))
        self.assertIn("accept the Terms", flashes, "status %s" % r.status_code)
        self.assertEqual(self.q("SELECT * FROM students WHERE email=?", "nt@t.local"), [])

    def test_teacher_ai_status_page(self):
        client = self.app.test_client()
        self.assertNotEqual(client.get("/teacher/ai-status").status_code, 200)
        self.assertEqual(self.teacher().get("/teacher/ai-status").status_code, 200)

    def test_teacher_can_run_pending_replies(self):
        from tests.appcase import CSRF
        r = self.teacher().post("/teacher/ai-status", data={"csrf_token": CSRF, "run": "1"})
        self.assertEqual(r.status_code, 302)

    def test_check_button_does_not_crash(self):
        from unittest import mock
        from tests.appcase import CSRF
        with mock.patch("requests.get", side_effect=OSError("offline")), \
             mock.patch("requests.post", side_effect=OSError("offline")):
            self.app.testing = True
            r = self.teacher().post("/teacher/ai-status", data={"csrf_token": CSRF})
        self.assertEqual(r.status_code, 200)

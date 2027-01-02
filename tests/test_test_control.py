# -*- coding: utf-8 -*-
"""Test Control bar of the Test Workspace (the page opened from Dashboard -> Recent tests)."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import re, unittest  # noqa: E402,E401

from appcase import AppCase, CSRF, q_item  # noqa: E402


class TestControl(AppCase):
    def bar(self, t, tid):
        html = t.get(f"/teacher/studio/tests/{tid}/questions").get_data(as_text=True)
        return re.search(r'<section class="card" id="testControl".*?</section>', html, re.S).group(0)

    def act(self, t, tid, action):
        r = self.post(t, f"/teacher/tests/{tid}/{action}", {"csrf_token": CSRF, "from": "workspace"})
        self.assertEqual(r.status_code, 302)
        return r.headers["Location"]

    def state(self, tid):
        return tuple(self.q("SELECT status, is_active, COALESCE(is_archived,0) FROM tests WHERE id=?", tid)[0])

    def test_lifecycle_stays_on_the_selected_test(self):
        t, other = self.published_test("Other")
        t, tid = self.new_test("Mine")
        here = f"/teacher/studio/tests/{tid}/questions"
        bar = self.bar(t, tid)
        for label in ("Publish", "Manage Questions", "Review Questions", "Test Settings", "View Results", "Delete Test"):
            self.assertIn(label, bar)
        for label in ("Unpublish", "Pause", "Resume", "Notify Again"):
            self.assertNotIn(label, bar)
        self.assertIn("disabled", bar)                      # nothing to publish yet
        self.add_questions(t, tid, [q_item()])

        self.assertTrue(self.act(t, tid, "publish").endswith(here))
        self.assertEqual(self.state(tid), ("published", 1, 0))
        bar = self.bar(t, tid)
        for label in ("Unpublish", "Pause", "Notify Again"):
            self.assertIn(label, bar)
        self.assertNotIn('href="#settings"', bar)

        sent = len(self.notifications())
        self.assertTrue(self.act(t, tid, "notify").endswith(here))
        self.assertEqual(len(self.notifications()), sent + 1)
        self.assertTrue(self.act(t, tid, "toggle").endswith(here))
        self.assertEqual(self.state(tid), ("published", 0, 0))
        self.assertIn("Resume", self.bar(t, tid))
        self.assertNotIn("Notify Again", self.bar(t, tid))
        self.act(t, tid, "toggle")
        self.assertTrue(self.act(t, tid, "unpublish").endswith(here))
        self.assertEqual(self.state(tid)[0], "draft")

        self.assertTrue(self.act(t, tid, "archive").endswith("/teacher/tests"))
        self.assertIn("Restore", self.bar(t, tid))
        self.assertNotIn("Publish", self.bar(t, tid))
        self.assertTrue(self.act(t, tid, "restore").endswith(here))
        self.assertEqual(self.state(other), ("published", 1, 0))      # never touched

    def test_all_tests_page_redirects_are_unchanged(self):
        t, tid = self.published_test("Plain")
        r = self.post(t, f"/teacher/tests/{tid}/toggle", {"csrf_token": CSRF})
        self.assertTrue(r.headers["Location"].endswith("/teacher/tests"))

    def test_student_and_anonymous_cannot_use_the_actions(self):
        _, tid = self.published_test("Guarded")
        before = self.state(tid)
        anon = self.app.test_client()
        with anon.session_transaction() as s:
            s["_csrf_token"] = CSRF
        for cl in (self.student(), anon):
            for action in ("toggle", "unpublish", "archive", "restore", "notify", "publish"):
                self.post(cl, f"/teacher/tests/{tid}/{action}", {"csrf_token": CSRF, "from": "workspace"})
        self.assertEqual(self.state(tid), before)


if __name__ == "__main__":
    unittest.main()

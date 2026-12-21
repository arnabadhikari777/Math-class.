# -*- coding: utf-8 -*-
"""AI Assistant full-screen page: same widget, same conversation (no new conversation, no AI backend change).
Run: python -m unittest tests.test_ai_fullscreen -v"""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import unittest  # noqa: E402

from appcase import AppCase  # noqa: E402

ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))


def read(*p):
    return open(_os.path.join(ROOT, *p), encoding="utf-8").read()


class AiFullscreen(AppCase):
    def test_01_student_gets_the_page_others_are_redirected(self):
        r = self.student().get("/ai/fullscreen?c=5&m=gemini&back=/dashboard")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("window.AIW_FULLSCREEN = true", html)
        self.assertIn("js/ai-widget.js", html)                      # the one existing widget, not a copy
        self.assertEqual(html.count("ai-widget.js"), 1)
        self.assertEqual(self.app.test_client().get("/ai/fullscreen").status_code, 302)
        self.assertEqual(self.teacher().get("/ai/fullscreen").status_code, 302)

    def test_02_page_creates_no_conversation(self):
        n = self.q("SELECT COUNT(*) FROM ai_conversations")[0][0]
        self.student().get("/ai/fullscreen")
        self.assertEqual(self.q("SELECT COUNT(*) FROM ai_conversations")[0][0], n)

    def test_03_widget_has_fullscreen_button_that_hands_over_state_and_is_hidden_during_a_test(self):
        js = read("static", "js", "ai-widget.js")
        self.assertIn("/ai/fullscreen?", js)
        for needle in ('"c=" + encodeURIComponent(conversationId)', '"m=" + encodeURIComponent(chosen)', "if (busy) return;",
                       "testHint()) fsBtn.style.display"):
            self.assertIn(needle, js, needle)
        self.assertIn("window.AIW_FULLSCREEN", js)
        self.assertIn(".aiw-panel.fs", read("static", "css", "ai-widget.css"))

    def test_04_back_target_is_same_site_only(self):
        js = read("static", "js", "ai-widget.js")
        self.assertIn('b.charAt(0) === "/" && b.charAt(1) !== "/"', js)      # no open redirect through ?back=

    def test_05_ai_api_is_unchanged(self):
        self.assertIn("/conversations/<int:cid>/messages", read("backend", "routes", "api", "ai_api.py").replace("'", '"'))


if __name__ == "__main__":
    unittest.main()

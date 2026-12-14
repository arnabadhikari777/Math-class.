# -*- coding: utf-8 -*-
"""Stage 6: the redesigned AI assistant widget. The behaviour is exercised in a DOM (jsdom) with a fake API;
the stylesheet is checked for the layout rules that matter on small phones."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import unittest  # noqa: E402

ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
NODE = shutil.which("node")


def _jsdom():
    for cand in (_os.environ.get("NODE_PATH", ""), _os.path.join(ROOT, "node_modules"), "/tmp/jsd/node_modules"):
        for p in cand.split(_os.pathsep):
            if p and _os.path.isdir(_os.path.join(p, "jsdom")):
                return p
    return None


def read(rel):
    with open(_os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


class AiWidgetStage6(unittest.TestCase):
    @unittest.skipUnless(NODE and _jsdom(), "node + jsdom are needed (npm install jsdom)")
    def test_01_widget_behaviour_in_a_dom(self):
        r = subprocess.run([NODE, _os.path.join(ROOT, "tests", "js", "ai-widget.dom.test.js")], capture_output=True, text=True, timeout=180,
                           env=dict(_os.environ, NODE_PATH=_jsdom()))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("WIDGET DOM OK", r.stdout)

    def test_02_warning_text_is_gone_everywhere_and_not_replaced(self):
        for rel in ("static/js/ai-widget.js", "static/css/ai-widget.css", "templates/base.html"):
            body = read(rel)
            self.assertNotRegex(body, r"(?i)teacher can review|review these chats|don.t share passwords|private details", rel)
        self.assertNotIn("aiw-note", read("static/js/ai-widget.js"))

    def test_03_layout_rules_for_small_phones(self):
        css = read("static/css/ai-widget.css")
        v3 = css.split("v3 - clean mobile-first redesign")[1]
        self.assertIn("@media (max-width: 520px)", v3)
        self.assertIn("var(--aiw-kb", v3)                                   # panel lifts above the soft keyboard
        self.assertIn("var(--aiw-vh", v3)                                   # ...and shrinks to the visible height
        self.assertIn("env(safe-area-inset-bottom", v3)                     # notch / gesture bar
        self.assertRegex(v3, r"\.aiw-title\s*\{[^}]*white-space:\s*nowrap")     # the AI name is never wrapped or cut
        self.assertRegex(v3, r"\.aiw-form textarea\s*\{[^}]*max-height")        # the input grows but is capped
        self.assertRegex(v3, r"\.aiw-ib\s*\{[^}]*width:\s*38px")                # touch-sized header buttons
        self.assertIn("font-size: 16px", v3)                                # no zoom-in when the input is focused
        self.assertIn("prefers-reduced-motion", v3)
        self.assertNotRegex(v3, r"background(-color)?:\s*#(fff|ffffff)\b")    # surfaces come from theme variables, so dark mode works

    def test_04_buttons_do_not_depend_on_the_icon_font(self):
        js = read("static/js/ai-widget.js")
        for name in ("clock-rotate-left", "plus", "minus", "xmark", "paper-plane", "robot", "pen", "trash"):
            self.assertRegex(js, r'"?%s"?\s*:\s*\[' % re.escape(name), name)
        self.assertIn("createElementNS", js)

    def test_05_every_button_has_an_accessible_name(self):
        js = read("static/js/ai-widget.js")
        for label in ("Chat history", "New chat", "Minimize", "Close", "Send message", "Choose which AI answers", "Search my chats"):
            self.assertIn(label, js)

    def test_06_old_big_model_button_row_is_gone(self):
        self.assertNotIn("aiw-chip", read("static/js/ai-widget.js"))
        self.assertNotIn(".aiw-pick", read("static/css/ai-widget.css"))


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""Stage 4: maths symbol library + equation editor. JS logic is run with Node (unit + jsdom DOM tests);
the Python side checks wiring and that equations survive storage unchanged (stored as plain LaTeX in $...$)."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
NODE = shutil.which("node")


def _jsdom_path():
    for cand in (_os.environ.get("NODE_PATH", ""), _os.path.join(ROOT, "node_modules"), "/tmp/jsd/node_modules"):
        for p in cand.split(_os.pathsep):
            if p and _os.path.isdir(_os.path.join(p, "jsdom")):
                return p
    return None


def _read(rel):
    with open(_os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


class MathStage4(AppCase):
    @unittest.skipUnless(NODE, "node is not installed")
    def test_01_library_unit_tests_in_node(self):
        r = subprocess.run([NODE, _os.path.join(ROOT, "tests", "js", "mathlib.test.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK", r.stdout)

    @unittest.skipUnless(NODE and _jsdom_path(), "node + jsdom are needed for the editor DOM tests (npm install jsdom)")
    def test_02_editor_dom_tests_in_jsdom(self):
        env = dict(_os.environ, NODE_PATH=_jsdom_path())
        r = subprocess.run([NODE, _os.path.join(ROOT, "tests", "js", "mathpad.dom.test.js")], capture_output=True, text=True,
                           timeout=120, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("DOM OK", r.stdout)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_03_all_touched_scripts_parse(self):
        for rel in ("static/js/mathlib.js", "static/js/mathpad.js", "static/js/ai-widget.js", "static/js/ui.js", "static/js/doubts.js"):
            r = subprocess.run([NODE, "--check", _os.path.join(ROOT, rel)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, rel + "\n" + r.stderr)

    def test_10_editor_is_loaded_for_students_and_teachers_not_visitors(self):
        for cl, url, expect in ((self.student(), "/doubts/new", True), (self.teacher(), "/teacher/doubts", True),
                                (self.app.test_client(), "/", False)):
            html = cl.get(url).get_data(as_text=True)
            self.assertEqual("js/mathpad.js" in html, expect, url)
            self.assertEqual("css/mathpad.css" in html, expect, url)

    def test_11_doubt_form_and_teacher_answer_box_have_the_editor(self):
        self.assertIn('data-mathpad-auto="1"', self.student().get("/doubts/new").get_data(as_text=True))
        self.assertIn('id="aText"', _read("templates/teacher/doubt_detail.html"))
        self.assertIn('data-mathpad-auto="1" id="aText"', _read("templates/teacher/doubt_detail.html"))

    def test_12_ai_widget_has_equation_button_shortcut_and_tap_to_edit(self):
        js = _read("static/js/ai-widget.js")
        for needle in ("aiw-mathbtn", "AMCMath.openFor(input)", 'e.key === "m"', '.closest(".aiw-math")', "Add to message"):
            self.assertIn(needle, js)

    def test_13_equation_text_is_stored_and_shown_unchanged_for_doubts(self):
        eq = r"Find $\frac{a+1}{b}$ and $$\int_0^1 x\,dx$$"
        cl = self.student()
        self.post(cl, "/doubts/new", {"subject": "Maths", "chapter": "Calc", "topic": "t", "question": eq, "token": "math-eq-1"})
        row = self.q("SELECT id, question FROM doubts WHERE client_token='math-eq-1'")[0]
        self.assertEqual(row["question"], eq)                                       # no mangling on save
        page = cl.get("/doubts/%d" % row["id"]).get_data(as_text=True)
        self.assertIn("math-render", page)
        self.assertIn("\\frac{a+1}{b}", page)                                        # raw LaTeX reaches the renderer

    def test_14_equation_in_ai_chat_is_stored_unchanged_and_reloaded(self):
        from backend.ai import provider
        eq = r"What is $\sqrt{x+1}$ when $x=3$?"
        cl = self.student()
        with mock.patch.object(provider, "is_enabled", return_value=True), \
             mock.patch.object(provider, "ask", lambda s, t, prefer=None: (r"It is $\sqrt{4}=2$.", "gemini")):
            r = cl.post("/api/v1/ai/chat", json={"message": eq}, headers={"X-CSRFToken": CSRF}).get_json()["data"]
        msgs = cl.get("/api/v1/ai/conversations/%d/messages" % r["conversation_id"]).get_json()["data"]
        texts = [m["content"] for m in (msgs["messages"] if isinstance(msgs, dict) else msgs)]
        self.assertIn(eq, texts)
        self.assertIn(r"It is $\sqrt{4}=2$.", texts)

    def test_15_prompt_asks_for_latex_math(self):
        from backend.ai import context
        self.assertIn("LaTeX", context.BASE_RULES)
        self.assertIn("$$\\frac{a}{b}$$", context.BASE_RULES)


if __name__ == "__main__":
    unittest.main()

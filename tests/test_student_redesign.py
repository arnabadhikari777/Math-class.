# -*- coding: utf-8 -*-
"""Public + student redesign: graph on every screen, Teacher Login demoted to the More menu, scoped student CSS,
real stats, dashboard structure, exam template (no inline CSS, review toggle) and dark-mode token hygiene."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import re, unittest  # noqa: E402,E401
from appcase import AppCase, ROOT  # noqa: E402


def read(*p):
    return open(_os.path.join(ROOT, *p), encoding="utf-8").read()


class PublicHome(AppCase):
    def setUp(self):
        super().setUp()
        self.body = self.app.test_client().get("/").get_data(as_text=True)

    def test_graph_svg_is_in_the_page_and_never_display_none(self):
        self.assertIn('class="lp-art"', self.body)
        for f in ("student.css", "app.css", "ds.css"):
            css = read("static", "css", f)
            for m in re.finditer(r"[^{}]*\.lp-art[^{}]*\{([^}]*)\}", css):
                self.assertNotRegex(m.group(1), r"display\s*:\s*none", f)

    def test_teacher_login_is_not_in_hero_or_main_nav_but_in_more_menu(self):
        hero = self.body[self.body.index('class="lp-hero"'):self.body.index('class="lp-stats-band"')]
        self.assertNotIn("teacher", hero.lower())
        head = self.body[self.body.index('<header class="topbar">'):self.body.index("</header>")]
        nav_main = head[:head.index('class="pub-more"')]
        self.assertNotIn("/teacher/login", nav_main)
        menu = head[head.index('id="pubMenu"'):]
        self.assertIn("/teacher/login", menu)
        self.assertNotIn("btn-teacher-login", self.body)
        self.assertEqual(self.app.test_client().get("/teacher/login").status_code, 200)   # route untouched

    def test_student_ctas_and_real_stats(self):
        self.assertIn("Register as Student", self.body); self.assertIn("Student Login", self.body)
        self.assertRegex(self.body, r'class="num">\d+\+</dd>')
        self.assertEqual(len(re.findall(r'class="num">\d+\+</dd>', self.body)), 3)

    def test_body_is_public_shell_and_student_css_loaded(self):
        self.assertIn("public-shell", self.body); self.assertIn("css/student.css", self.body)


class Scoping(AppCase):
    def test_student_css_not_loaded_for_teacher_pages(self):
        b = self.teacher().get("/teacher/dashboard").get_data(as_text=True)
        self.assertNotIn("css/student.css", b); self.assertNotIn("public-shell", b)

    def test_student_css_is_fully_scoped(self):
        css = read("static", "css", "student.css")
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        for m in re.finditer(r"([^{}@]+)\{", css):
            sels, depth, cur = [], 0, ""
            for ch in m.group(1):
                depth += ch in "(["; depth -= ch in ")]"
                if ch == "," and depth == 0:
                    sels.append(cur.strip()); cur = ""
                else:
                    cur += ch
            sels.append(cur.strip()); sels = [x for x in sels if x]
            for s in sels:
                if re.match(r"^(\d+%|from|to|media\b|keyframes\b|supports\b)", s) or s.startswith("("):
                    continue
                self.assertRegex(s, r"^(body\.(student|public)-shell|body\.exam-page|\.lp|\.sd|\.sdh|\.kpi|\.tl|\.acct-menu|@)|^\s*\.(lp|sd|sdh|kpi|tl)-?",
                                 "unscoped selector in student.css: " + s)


class Dashboard(AppCase):
    def test_dashboard_structure(self):
        b = self.student().get("/dashboard").get_data(as_text=True)
        self.assertEqual(b.count('class="sd-act"'), 4)
        for k in ("sdh-name", "sdh-meta", "sdh-kpis", "Available tests", "Recent Activity log", "AI assistant"):
            self.assertIn(k, b)
        self.assertNotIn("<style", b.split("<body")[1])                      # no inline CSS blocks
        self.assertIn("/ai/fullscreen", b)                                    # real AI entry point


class ExamTemplate(AppCase):
    def test_exam_template_has_no_inline_style_block_and_has_review_toggle(self):
        t = read("templates", "student", "take_test.html")
        self.assertNotIn("<style", t)
        self.assertIn("data-review", t)
        self.assertIn("REVIEW", t)


class DarkModeTokens(AppCase):
    def test_no_light_only_fallback_colours_in_student_css(self):
        for f in ("student.css", "settings.css"):
            css = read("static", "css", f)
            self.assertNotRegex(css, r"var\(--card\s*,\s*#fff\)")


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""Phase 3 layout audit: every important page at the 9 required widths (light) + 4 widths (dark).
Re-uses the JS checks of mobile_audit.py (overflow, header reachability, tap targets, input font size, floating overlaps)
and the seeded data of design_shots.py. Prints every problem; exits 1 when there is any.

    python tests/browser/design_audit.py
    WIDTHS=320,390 THEMES=light python tests/browser/design_audit.py
"""
import json, os, sys, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design_shots as ds  # noqa: E402
from mobile_audit import JS_AUDIT, JS_INTERACT  # noqa: E402

WIDTHS = [int(x) for x in os.environ.get("WIDTHS", "320,360,375,390,430,768,1024,1366,1920").split(",")]
DARK_WIDTHS = (320, 390, 768, 1366)
THEMES = os.environ.get("THEMES", "light,dark").split(",")


class Audit(ds.Shots):
    def test_shots(self):  # disable the inherited screenshot test
        self.skipTest("audit only")

    def test_audit(self):
        from playwright.sync_api import sync_playwright
        self.seed()
        stu, tea = self.cookie(self.student_cl()), self.cookie(self.teacher())
        cl_c = self.student_cl()
        self.post(cl_c, "/test/%d/continue" % self.tid2)
        confirm = self.cookie(cl_c)
        cl_e = self.app.test_client()
        with cl_e.session_transaction() as s:
            s.update(student_id=self.other_ids[1], student_name="Ayan Das", student_class="TEN", sv=0, _csrf_token=ds.CSRF)
        self.post(cl_e, "/test/%d/continue" % self.tid2)
        self.post(cl_e, "/test/%d/start" % self.tid2)
        exam = self.cookie(cl_e)
        t = self.tid
        pages = {
            "public": (None, ["/", "/login", "/register", "/teacher/login", "/contact", "/download", "/forgot-password"]),
            "student": (stu, ["/dashboard", "/notes", "/chat", "/chat/%d" % self.cid, "/profile", "/settings", "/doubts", "/doubts/new",
                              "/doubts/%d" % self.d_wait, "/test/%d/result" % t, "/test/%d/leaderboard" % t]),
            "confirm": (confirm, ["/test/%d/confirm" % self.tid2]),
            "exam": (exam, ["/test/%d/exam" % self.tid2]),
            "teacher": (tea, ["/teacher/dashboard", "/teacher/students", "/teacher/tests", "/teacher/tests/create", "/teacher/doubts",
                              "/teacher/announcements", "/teacher/tests/%d/results" % t, "/teacher/studio/workspace",
                              "/teacher/studio/tests/%d/questions" % t, "/teacher/studio/library", "/teacher/bank/questions",
                              "/teacher/bank/questions/new", "/teacher/bank/images", "/teacher/tests/%d/review" % t,
                              "/teacher/tests/%d/settings" % t, "/teacher/tests/%d/questions" % t, "/teacher/hybrid/bank",
                              "/teacher/students/admit", "/teacher/notes/upload", "/teacher/contacts", "/teacher/activity",
                              "/teacher/login-activity", "/teacher/cleanup", "/teacher/tests/%d/result/1" % t]),
        }
        fa, fonts = ds.fa_css(), ds.font_css()
        report, total = [], 0
        with sync_playwright() as p:
            b = p.chromium.launch()
            for role, (ck, paths) in pages.items():
                for theme in THEMES:
                    for W in WIDTHS:
                        if theme == "dark" and W not in DARK_WIDTHS:
                            continue
                        ctx = b.new_context(viewport={"width": W, "height": 740 if W < 700 else 900}, has_touch=W < 700,
                                            is_mobile=W < 700, color_scheme=theme)
                        if ck:
                            ctx.add_cookies([ck])
                        ctx.add_init_script("try{localStorage.setItem('amc-theme','%s')}catch(e){}" % theme)

                        def handler(route):
                            u = route.request.url
                            if u.startswith("http://127.0.0.1"):
                                return route.continue_()
                            if "font-awesome" in u and u.endswith(".css"):
                                return route.fulfill(status=200, content_type="text/css", body=fa)
                            if "fonts.googleapis.com" in u:
                                return route.fulfill(status=200, content_type="text/css", body=fonts)
                            if "res.cloudinary.com" in u:
                                return route.fulfill(status=200, content_type="image/svg+xml", body=ds.AVATAR_SVG)
                            return route.abort()
                        ctx.route("**/*", handler)
                        ctx.set_default_timeout(15000)
                        for path in paths:
                            total += 1
                            pg = ctx.new_page()
                            errs = []
                            pg.on("pageerror", lambda e, errs=errs: errs.append("JS: " + str(e)[:140]))
                            try:
                                r = pg.goto("http://127.0.0.1:%d%s" % (ds.PORT, path), wait_until="domcontentloaded", timeout=15000)
                                pg.wait_for_timeout(200)
                                issues = list(pg.evaluate(JS_AUDIT)["issues"]) + errs
                                if r and r.status >= 400:
                                    issues.append("HTTP %d" % r.status)
                                if path in ("/dashboard", "/teacher/dashboard", "/login") and W <= 1024:
                                    issues += pg.evaluate(JS_INTERACT)
                            except Exception as e:  # noqa: BLE001
                                issues = ["EXC " + str(e)[:120]]
                            if issues:
                                report.append("%s %s %dpx %s: %s" % (role, theme, W, path, "; ".join(issues)))
                            pg.close()
                        ctx.close()
                print("done", role, flush=True)
            b.close()
        print("\n".join(report) if report else "no layout issues")
        print("\nAUDIT SUMMARY: %d of %d page/viewport combinations have issues" % (len(report), total), flush=True)
        json.dump(report, open("/tmp/design_audit.json", "w"), indent=1)
        self.assertEqual(report, [])


if __name__ == "__main__":
    unittest.main(verbosity=1)

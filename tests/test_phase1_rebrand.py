# -*- coding: utf-8 -*-
"""Phase 1: the site is called "Unpredictable Class" + small Math Class bug fixes.

Everything runs against a temporary copy of the project (see appcase.AppCase). Not covered here (needs a real phone /
browser): the installed-PWA name on a home screen and real push delivery - see PHASE1_TEST_REPORT_BN.md."""
import json, os, re, subprocess, sys, unittest

from appcase import AppCase, CSRF, ROOT  # noqa: E402

OLD_NAMES = re.compile(r"Arnab Math Class|ArnabMathClass|MathMania|Math Class", re.I)
# not part of this site (separate projects) or historical records - never rebranded in Phase 1
SKIP_DIRS = {"hybrid-question-maker", "chat-status-engine", "tests", "__pycache__", "node_modules", "uploads", ".git", "Doc"}
SKIP_FILES = {"APPLY.txt", "AUDIT_AND_IMPROVEMENT_REPORT.md", "BUGFIX_REPORT_BN.md", "BUGFIX_SUMMARY.md",
              "CATEGORY_GROUPING_REPORT_BN.md", "CHANGELOG_DOUBTBOX_MOBILE.md", "FILE_CHANGES_BN.md", "MERGE_REPORT_BN.md",
              "PWA_FIX_REPORT.md", "TEST_REPORT_BN.md", "AI_TOKEN_OPTIMIZATION_REPORT_BN.md", "ANSWER_VERIFICATION_REPORT_BN.md",
              "PHASE1_CHANGELOG_BN.md", "PHASE1_TEST_REPORT_BN.md"}
EXTS = (".py", ".html", ".css", ".js", ".json", ".yaml", ".yml", ".example")


class Branding(AppCase):
    def test_no_old_site_name_in_the_site_files(self):
        hits = []
        for d, dirs, files in os.walk(ROOT):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for f in files:
                if f in SKIP_FILES or not (f.endswith(EXTS) or f in ("README.md", "DEPLOYMENT_GUIDE_BN.md", "MERGE_DEPLOYMENT_GUIDE_BN.md")):
                    continue
                p = os.path.join(d, f)
                with open(p, encoding="utf-8", errors="replace") as fh:
                    for i, line in enumerate(fh, 1):
                        if OLD_NAMES.search(line):
                            hits.append("%s:%d" % (os.path.relpath(p, ROOT), i))
        self.assertEqual(hits, [], "old site name still present")

    def test_config_and_readme(self):
        from backend import config
        self.assertEqual(config.SITE_NAME, "Unpredictable Class")
        self.assertEqual(config.EMAIL_SENDER_NAME, "Unpredictable Class")   # default when EMAIL_SENDER_NAME is not set in .env
        self.assertTrue(open(os.path.join(ROOT, "README.md"), encoding="utf-8").read().startswith("# Unpredictable Class"))

    def test_pages_titles_and_header(self):
        c = self.app.test_client
        for path in ("/", "/login", "/register", "/teacher/login", "/forgot-password", "/contact", "/download"):
            r = c().get(path)
            self.assertEqual(r.status_code, 200, path)
            html = r.get_data(as_text=True)
            self.assertRegex(html, r"<title>[^<]*Unpredictable Class</title>", path)
            self.assertIn('content="Unpredictable Class"', html, path)           # application-name / apple title
            self.assertIn('aria-label="Unpredictable Class - home"', html, path)
            self.assertIn('<span class="nm-a">Unpredictable</span><span class="nm-b">Class</span>', html, path)
            self.assertIsNone(OLD_NAMES.search(html), path)

    def test_dashboards(self):
        for r in (self.teacher().get("/teacher/dashboard"), self.teacher().get("/teacher/students")):
            self.assertEqual(r.status_code, 200)
            self.assertIsNone(OLD_NAMES.search(r.get_data(as_text=True)))

    def test_manifest_and_service_worker(self):
        m = self.app.test_client().get("/manifest.json")
        self.assertEqual(m.status_code, 200)
        data = json.loads(m.get_data(as_text=True))
        self.assertEqual((data["name"], data["short_name"]), ("Unpredictable Class", "Unpredictable Class"))
        self.assertNotRegex(json.dumps(data), OLD_NAMES)
        js = open(os.path.join(ROOT, "static", "sw.js"), encoding="utf-8").read()
        self.assertIn("unpredictable-class-v18", js)           # new cache name: installed apps drop the old cache on activate
        self.assertIn("title: 'Unpredictable Class'", js)       # fallback title of a push notification
        self.assertNotRegex(js, OLD_NAMES)

    def test_email_pdf_and_assistant_prompt(self):
        from backend.services import email_service
        from backend.ai import context
        subject, body = email_service._otp_texts("123456", "registration")[:2]
        self.assertIn("Unpredictable Class", subject + body)
        self.assertIsNone(OLD_NAMES.search(subject + body))
        self.assertIn("'Unpredictable Class'", context.BASE_RULES)
        self.assertIsNone(OLD_NAMES.search(context.BASE_RULES))

    def test_integration_identifiers_were_not_renamed(self):
        """Changing these would break the connected services / stored files, so they stay as they were."""
        cfg = open(os.path.join(ROOT, "backend", "config.py"), encoding="utf-8").read()
        self.assertIn('"math-class"', cfg)                       # HYBRID_SSO_ISSUER default (HQM checks it)
        self.assertIn('"arnab-math-class"', cfg)                 # CHAT_STATUS_ISSUER default
        store = open(os.path.join(ROOT, "backend", "services", "image_store.py"), encoding="utf-8").read()
        self.assertIn('"arnab-math-class"', store)               # CLOUDINARY_FOLDER default: existing images live there
        tz = open(os.path.join(ROOT, "backend", "utils", "timeutil.py"), encoding="utf-8").read()
        self.assertIn("MATHCLASS_LEGACY_NAIVE_TZ", tz)


class NamesStayAsGiven(AppCase):
    def test_restore_handles_mangled_placeholders(self):
        from backend.ai import names
        student, ai = "Arnab Adhikari", "Anubhab Dutta"
        for text in ("[[STUDENT_NAME]]", "[[ student_name ]]", "[[STUDENT NAME]]", "[[STUDENT-NAME]]", "[STUDENT_NAME]",
                     "{{STUDENT_NAME}}", "[[STUDENT\\_NAME]]", "**[[STUDENT_NAME]]**"):
            self.assertIn(student, names.restore("নমস্কার " + text + "!", student, ai), text)
            self.assertNotIn("NAME", names.restore(text, student, ai), text)
        for text in ("[[AI_NAME]]", "[[AI NAME]]", "{{ai_name}}", "[AI-NAME]"):
            self.assertEqual(names.restore(text, student, ai), ai, text)
        # ordinary brackets are untouched
        self.assertEqual(names.restore("[1] and [x] and {a}", student, ai), "[1] and [x] and {a}")

    def test_mask_then_restore_is_exact(self):
        from backend.ai import names
        for student in ("Arnab Adhikari", "Soumya Dâs", "অর্ণব অধিকারী"):
            masked = names.mask("Hi %s, I am Anubhab Dutta." % student, student, "Anubhab Dutta")
            self.assertNotIn(student, masked)
            self.assertEqual(names.restore(masked, student, "Anubhab Dutta"), "Hi %s, I am Anubhab Dutta." % student)

    def test_teacher_edit_keeps_the_exact_spelling(self):
        t = self.teacher()
        name = "Soumyadeep  Dâs"          # accents and a double space are the teacher's own spelling
        r = t.post("/teacher/students/%d/edit" % self.stu, data={"csrf_token": CSRF, "name": name, "class_name": "TEN", "roll": "1",
                                                                   "mobile": "", "bio": "", "notes_internal": ""})
        self.assertIn(r.status_code, (302, 303))
        self.assertEqual(self.q("SELECT name FROM students WHERE id=?", self.stu)[0]["name"], name)
        self.assertIn("Soumyadeep", t.get("/teacher/students").get_data(as_text=True))


class StudentManagementUi(AppCase):
    def _add(self, name, email):
        import sqlite3
        from datetime import datetime
        c = sqlite3.connect(self.db)
        c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
                  " VALUES (?,?,?,?,?,?,1,?,0,0)", (name, "TEN", "9", email, "9000000009", "x", datetime.now().isoformat()))
        c.commit(); c.close()

    def test_search_treats_percent_and_underscore_literally(self):
        self._add("Zed 100% Sure", "zed@t.local")
        self._add("Plain Pat", "pat@t.local")
        t = self.teacher()
        pct = t.get("/teacher/students?q=%25").get_data(as_text=True)          # q=%
        self.assertIn("Zed 100% Sure", pct)
        self.assertNotIn("Plain Pat", pct)                                      # before the fix "%" matched everyone
        under = t.get("/teacher/students?q=_").get_data(as_text=True)           # q=_
        self.assertNotIn("Plain Pat", under)
        self.assertIn("Plain Pat", t.get("/teacher/students?q=pat%40t").get_data(as_text=True))   # normal search still works

    def test_list_page_renders_and_mobile_labels(self):
        html = self.teacher().get("/teacher/students").get_data(as_text=True)
        self.assertIn('data-label="Status"', html)
        for label in ("Edit", "History", "Admit Student", "Export CSV"):
            self.assertIn(label, html)


class AnnouncementPushTtl(unittest.TestCase):
    def _ttl(self, **env):
        code = "from backend import config as c;print(c.ANNOUNCEMENT_PUSH_TTL_SECONDS)"
        e = {k: v for k, v in os.environ.items() if k != "ANNOUNCEMENT_PUSH_TTL_SECONDS"}
        e.update(env)
        return int(subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, env=e, text=True).split()[-1])

    def test_default_is_three_days(self):
        self.assertEqual(self._ttl(), 3 * 86400)

    def test_env_controls_it_and_bad_values_fall_back_to_three_days(self):
        self.assertEqual(self._ttl(ANNOUNCEMENT_PUSH_TTL_SECONDS="86400"), 86400)
        for bad in ("abc", "-5", "0", "99999999999"):
            self.assertEqual(self._ttl(ANNOUNCEMENT_PUSH_TTL_SECONDS=bad), 3 * 86400, bad)

    def test_env_example_documents_it(self):
        env = open(os.path.join(ROOT, ".env.example"), encoding="utf-8").read()
        self.assertRegex(env, r"(?m)^ANNOUNCEMENT_PUSH_TTL_SECONDS=259200")


if __name__ == "__main__":
    unittest.main()

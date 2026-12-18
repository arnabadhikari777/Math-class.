# -*- coding: utf-8 -*-
"""Hybrid Question Maker integration inside Unpredictable Class (Cloudinary mocked, no network, no MongoDB: Unpredictable Class never connects to it).
Run: python -m unittest tests.test_hybrid -v"""
import sys as _sys, os as _os  # TESTS_DIR_ON_PATH
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import base64, hashlib, hmac, importlib, io, json, os, re, shutil, sqlite3, sys, tempfile, unittest
from datetime import datetime
from unittest import mock
from urllib.parse import parse_qs, unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSRF = "tok"
SECRET = "hybrid-sso-secret-0123456789abcdef-xyz"
FRONT, API = "https://hqm-frontend.onrender.com", "https://hqm-backend.onrender.com"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def b64d(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def verify_token(tok, secret=SECRET):
    h, b, s = tok.split(".")
    want = base64.urlsafe_b64encode(hmac.new(secret.encode(), (h + "." + b).encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    assert hmac.compare_digest(want, s), "bad signature"
    assert json.loads(b64d(h)) == {"alg": "HS256", "typ": "JWT"}
    return json.loads(b64d(b))


def Q(text, correct="B", **kw):
    d = {"id": "q-" + hashlib.md5(text.encode()).hexdigest()[:12], "question_text": text, "options": {"A": "1", "B": "2", "C": "3", "D": "4"}, "correct_option": correct}
    d.update(kw)
    return d


class HybridTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="hybrid-test-")
        cls.proj = os.path.join(cls.tmp, "p")
        shutil.copytree(ROOT, cls.proj, ignore=shutil.ignore_patterns("backups", ".secret_key", "__pycache__", ".env", "tests", "hybrid-question-maker", "node_modules"))
        cls.db = os.path.join(cls.proj, "database.db")
        __import__("legacy").ensure_legacy_db(cls.db)
        os.environ.update({"FORCE_HTTPS": "0", "SECRET_KEY": "x", "TEACHER_USERNAME": "sir", "TEACHER_PASSWORD": "TeacherPass123",
                           "CLOUDINARY_CLOUD_NAME": "demo", "CLOUDINARY_API_KEY": "123456789012345", "CLOUDINARY_API_SECRET": "s",
                           "HYBRID_FRONTEND_URL": FRONT, "HYBRID_API_URL": API, "HYBRID_SSO_SECRET": SECRET})
        sys.path.insert(0, cls.proj)
        for n in [m for m in sys.modules if m == "app" or m == "backend" or m.startswith("backend.")]:
            del sys.modules[n]
        cls.app = importlib.import_module("app").app
        cls.app.config["TESTING"] = True
        c = sqlite3.connect(cls.db)
        now = datetime.now().isoformat()
        cls.sid = c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,session_version) VALUES ('S','TEN','1','s@t.l','9','x',1,?,0)", (now,)).lastrowid
        cls.draft = c.execute("INSERT INTO tests (title,subject,class_name,duration_minutes,is_active,created_at) VALUES ('Draft test','M','TEN',30,1,?)", (now,)).lastrowid
        cls.pub = c.execute("INSERT INTO tests (title,subject,class_name,duration_minutes,is_active,created_at) VALUES ('Published test','M','TEN',30,1,?)", (now,)).lastrowid
        c.execute("UPDATE tests SET status='published' WHERE id=?", (cls.pub,))
        cls.cat = c.execute("INSERT INTO bank_categories (name, created_at) VALUES ('Geometry', ?)", (now,)).lastrowid
        cls.img = c.execute("INSERT INTO bank_images (category_id, url, public_id, created_at) VALUES (?,?,?,?)",
                            (cls.cat, "https://res.cloudinary.com/demo/image/upload/v1/tri.png", "arnab/tri", now)).lastrowid
        c.commit(); c.close()

    @classmethod
    def tearDownClass(cls):
        sys.path.remove(cls.proj); shutil.rmtree(cls.tmp, ignore_errors=True)

    def teacher(self):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s.update(is_teacher=True, _csrf_token=CSRF)
        return c

    def student(self):
        c = self.app.test_client()
        with c.session_transaction() as s:
            s.update(student_id=self.sid, student_name="S", student_class="TEN", sv=0, _csrf_token=CSRF)
        return c

    def q(self, sql, *a):
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row
        try: return c.execute(sql, a).fetchall()
        finally: c.close()

    def imp(self, c, test_id, questions, **extra):
        return c.post("/teacher/hybrid/import/%d" % test_id, json={"questions": questions, **extra}, headers={"X-CSRFToken": CSRF})

    # --------------------------------------------------------------- access
    def test_01_access_control(self):
        for who in (self.app.test_client(), self.student()):
            self.assertEqual(who.get("/teacher/hybrid/launch").status_code, 302)
            self.assertEqual(who.get("/teacher/hybrid/bank").status_code, 302)
            for url in ("/teacher/hybrid/launch-token", "/teacher/hybrid/import/%d" % self.draft, "/teacher/hybrid/images/upload"):
                # anonymous visitors have no CSRF token yet, so the site-wide CSRF check (400) may fire before the teacher check (401)
                self.assertIn(who.post(url, json={}, headers={"X-CSRFToken": CSRF}).status_code, (400, 401))
        st = self.student()
        for url in ("/teacher/hybrid/launch-token", "/teacher/hybrid/import/%d" % self.draft, "/teacher/hybrid/images/upload"):
            self.assertEqual(st.post(url, json={}, headers={"X-CSRFToken": CSRF}).status_code, 401)
            self.assertEqual(who.get("/teacher/hybrid/images").status_code, 401)
        r = self.student().get("/teacher/hybrid/launch")
        self.assertNotIn(FRONT, r.headers["Location"])

    def test_02_csrf_is_enforced(self):
        t = self.teacher()
        self.assertEqual(t.post("/teacher/hybrid/launch-token", json={}).status_code, 400)
        self.assertEqual(t.post("/teacher/hybrid/import/%d" % self.draft, json={"questions": [Q("x y z w")]}).status_code, 400)
        self.assertEqual(self.q("SELECT COUNT(*) c FROM bank_questions")[0]["c"], 0)

    # --------------------------------------------------------------- single sign-on
    def test_03_launch_redirect_and_token(self):
        t = self.teacher()
        r = t.get("/teacher/hybrid/launch")
        self.assertEqual(r.status_code, 302)
        loc = r.headers["Location"]
        self.assertTrue(loc.startswith(FRONT + "/#launch="), loc)
        self.assertNotIn("?", loc.split("#")[0])                       # the token is in the fragment, never in a query string
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        frag = parse_qs(loc.split("#", 1)[1])
        claims = verify_token(frag["launch"][0])
        self.assertEqual((claims["iss"], claims["aud"], claims["typ"], claims["sub"]), ("math-class", "hybrid-question-maker", "launch", "teacher"))
        self.assertEqual(claims["exp"] - claims["iat"], 60)
        self.assertGreaterEqual(len(claims["jti"]), 16)
        self.assertTrue(unquote(frag["back"][0]).endswith("/teacher/hybrid/bank"))        # a clear way back to Math Class
        self.assertNotIn(SECRET, loc)
        again = parse_qs(t.get("/teacher/hybrid/launch").headers["Location"].split("#", 1)[1])
        self.assertNotEqual(verify_token(again["launch"][0])["jti"], claims["jti"])         # every launch has its own nonce

    def test_04_launch_token_json(self):
        r = self.teacher().post("/teacher/hybrid/launch-token", json={}, headers={"X-CSRFToken": CSRF})
        j = r.get_json()
        self.assertTrue(j["ok"] and j["api_url"] == API)
        self.assertEqual(verify_token(j["token"])["typ"], "launch")
        self.assertNotIn(SECRET, r.get_data(as_text=True))
        with self.assertRaises(AssertionError):
            verify_token(j["token"], "another-secret-another-secret-123456")

    def test_05_csp_allows_only_the_hybrid_api_origin(self):
        csp = self.teacher().get("/teacher/hybrid/bank").headers["Content-Security-Policy"]
        connect = [p for p in csp.split(";") if p.strip().startswith("connect-src")][0]
        self.assertIn(API, connect)
        self.assertNotIn("*", connect)
        self.assertNotIn(FRONT, connect)

    # --------------------------------------------------------------- the page
    def test_06_bank_page(self):
        html = self.teacher().get("/teacher/hybrid/bank").get_data(as_text=True)
        self.assertIn("Hybrid Question Bank", html)
        self.assertIn("Draft test", html)
        self.assertNotIn("Published test", html)                       # only DRAFT tests can receive questions
        self.assertNotIn(SECRET, html)
        self.assertIn(API, html)
        self.assertNotIn("onclick=", html)                              # CSP forbids inline handlers
        dash = self.teacher().get("/teacher/dashboard").get_data(as_text=True)
        self.assertIn("/teacher/hybrid/launch", dash)
        self.assertIn("Hybrid Question Maker", dash)

    def test_06b_bank_page_is_simplified_but_keeps_every_function(self):
        """Phase 4: fewer visible buttons, bulk actions only after a selection, automatic metadata, no blanket 'Answer not verified'."""
        html = self.teacher().get("/teacher/hybrid/bank").get_data(as_text=True)
        js = open("static/js/hybrid_bank.js", encoding="utf-8").read()
        css = open("static/css/hybrid_bank.css", encoding="utf-8").read()
        # the bulk-action bar starts hidden and is only shown by the script once something is selected
        self.assertRegex(html, r'id="hqb-actions"[^>]*\bhidden\b')
        self.assertIn('$("hqb-actions").hidden = n === 0', js)
        # one primary action in the edit form; approval is a checkbox, not a competing "Save & approve" button
        self.assertNotIn("Save &amp; approve", html)
        self.assertEqual(html.count('id="e-save"'), 1)
        edit = html[html.index('id="hqb-edit"'):html.index('id="hqb-img"')]
        self.assertEqual(edit.count("btn-primary"), 1)
        # subject / topic / difficulty are detected automatically: shown as one compact line inside a collapsed block, still editable, never removed
        self.assertIn('id="e-detected"', html)
        for field in ("e-subject", "e-topic", "e-diff"):
            self.assertIn(f'id="{field}"', html)
        self.assertIn("if (!q || $(\"e-subject\").value !== (q.subject || \"\")) body.subject", js)     # untouched = not sent = no accidental manual override
        # the secondary actions share one menu; Edit stays visible
        self.assertIn('class: "hqb-menu"', js)
        self.assertIn('"Edit"', js)
        self.assertIn(".hqb-menu-list", css)
        # the blanket badge is gone; the answer badges say where the answer came from
        self.assertNotIn("Answer not verified", js)
        for text in ("Answer from source", "Answer checked", "Answer differs from check", "Check the answer"):
            self.assertIn(text, js)
        # filters: search + set + ONE status filter (the separate image filter is merged into it)
        self.assertNotIn('id="hqb-image"', html)
        self.assertIn('value="image"', html)
        # nothing that existed was removed
        for keep in ("hqb-add", "hqb-bulkdel", "hqb-history", "hqb-rename", "hqb-delset", "hqb-new", "hqb-test", "hqb-marks", "hqb-more"):
            self.assertIn(f'id="{keep}"', html)
        self.assertNotIn("onclick=", html)

    # --------------------------------------------------------------- image library (existing system)
    def test_07_images_list_and_upload_use_the_existing_image_service(self):
        t = self.teacher()
        j = t.get("/teacher/hybrid/images").get_json()
        self.assertEqual([i["id"] for i in j["images"]], [self.img])
        with mock.patch("backend.services.cloudinary_client.requests.post") as rp:
            rp.return_value = mock.Mock(status_code=200, json=lambda: {"secure_url": "https://res.cloudinary.com/demo/image/upload/v1/new.png", "public_id": "arnab/new", "width": 5, "height": 5, "bytes": 72, "format": "png"})
            r = t.post("/teacher/hybrid/images/upload", data={"image": (io.BytesIO(PNG), "fig.png"), "category_name": "Graphs"}, headers={"X-CSRFToken": CSRF}, content_type="multipart/form-data")
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            self.assertEqual(rp.call_count, 1)
            bad = t.post("/teacher/hybrid/images/upload", data={"image": (io.BytesIO(b"<html>"), "evil.png"), "category_name": "Graphs"}, headers={"X-CSRFToken": CSRF}, content_type="multipart/form-data")
            self.assertEqual(bad.status_code, 400)
            self.assertEqual(rp.call_count, 1)                            # the fake image never reached Cloudinary
            nocat = t.post("/teacher/hybrid/images/upload", data={"image": (io.BytesIO(PNG), "fig.png")}, headers={"X-CSRFToken": CSRF}, content_type="multipart/form-data")
            self.assertEqual(nocat.status_code, 400)
            self.assertEqual(t.post("/teacher/hybrid/images/upload", data={}, headers={"X-CSRFToken": CSRF}, content_type="multipart/form-data").status_code, 400)
        self.assertEqual(len(self.q("SELECT * FROM bank_images WHERE public_id='arnab/new'")), 1)
        self.assertEqual(self.q("SELECT name FROM bank_categories WHERE name='Graphs'")[0]["name"], "Graphs")

    # --------------------------------------------------------------- import into the existing exam system
    def test_08_import_uses_existing_tables_and_rules(self):
        t = self.teacher()
        r = self.imp(t, self.draft, [Q("What is 1 + 1?", "B"), Q("বাংলা প্রশ্ন: ২ + ২ = ?", "D"), Q("Needs picture", "A", requires_image=True),
                                     Q("No answer", None), {"id": "q-x"}, "junk", Q("  ", "A")], marks=3)
        j = r.get_json()
        self.assertEqual(r.status_code, 200, j)
        self.assertEqual((j["added"], j["rejected"], j["skipped"]), (2, 5, 0))
        reasons = {x["id"]: x["reason"] for x in j["results"] if x["status"] == "rejected"}
        self.assertIn("Image Required", reasons[Q("Needs picture")["id"]])
        self.assertIn("correct answer", reasons[Q("No answer")["id"]])
        bank = self.q("SELECT * FROM bank_questions ORDER BY id")
        self.assertEqual([b["question_text"] for b in bank], ["What is 1 + 1?", "বাংলা প্রশ্ন: ২ + ২ = ?"])
        self.assertTrue(all(b["content_hash"] for b in bank))
        qs = self.q("SELECT * FROM questions WHERE test_id=? ORDER BY sort_order, id", self.draft)
        self.assertEqual(len(qs), 2)
        self.assertEqual([(x["option_a"], x["option_b"], x["option_c"], x["option_d"], x["correct_option"], x["marks"]) for x in qs],
                         [("1", "2", "3", "4", "B", 3), ("1", "2", "3", "4", "D", 3)])
        self.assertEqual([x["source_bank_id"] for x in qs], [b["id"] for b in bank])

    def test_09_duplicates_are_protected_twice(self):
        t = self.teacher()
        before_bank = len(self.q("SELECT id FROM bank_questions"))
        before_q = len(self.q("SELECT id FROM questions WHERE test_id=?", self.draft))
        j = self.imp(t, self.draft, [Q("What is 1 + 1?", "B"), Q("Fresh question 9?", "C")]).get_json()
        self.assertEqual((j["added"], j["skipped"]), (1, 1))
        self.assertEqual(len(self.q("SELECT id FROM bank_questions")), before_bank + 1)      # existing bank question reused, not copied again
        self.assertEqual(len(self.q("SELECT id FROM questions WHERE test_id=?", self.draft)), before_q + 1)
        j = self.imp(t, self.draft, [Q("Same twice?", "A"), Q("Same twice?", "A")]).get_json()
        self.assertEqual(j["added"], 1)
        self.assertEqual(j["skipped"], 1)

    def test_10_draft_publish_rules_are_respected(self):
        t = self.teacher()
        r = self.imp(t, self.pub, [Q("Never lands in a published test", "A")])
        self.assertEqual(r.status_code, 409)
        self.assertEqual(len(self.q("SELECT id FROM questions WHERE test_id=?", self.pub)), 0)
        self.assertEqual(len(self.q("SELECT id FROM bank_questions WHERE question_text LIKE 'Never lands%'")), 0)   # nothing was half-written
        self.assertEqual(self.imp(t, 99999, [Q("x y z w", "A")]).status_code, 404)

    def test_11_image_attached_questions(self):
        t = self.teacher()
        j = self.imp(t, self.draft, [Q("Find angle A in the figure", "C", requires_image=True, image={"id": self.img, "url": "https://evil.example/x.png"})]).get_json()
        self.assertEqual(j["added"], 1)
        row = self.q("SELECT * FROM questions WHERE question_text='Find angle A in the figure'")[0]
        self.assertEqual(row["bank_image_id"], self.img)
        self.assertEqual(row["image_url"], "https://res.cloudinary.com/demo/image/upload/v1/tri.png")     # URL comes from OUR library, never from the browser
        j = self.imp(t, self.draft, [Q("Ghost image question", "A", image={"id": 987654})]).get_json()
        self.assertEqual((j["added"], j["rejected"]), (0, 1))
        for bad in ({"id": True}, {"id": "5"}, {"id": 0}, {"id": -3}):
            self.assertEqual(self.imp(t, self.draft, [Q("Bad image id %s" % bad["id"], "A", image=bad)]).get_json()["rejected"], 1)

    def test_12_input_validation(self):
        t = self.teacher()
        self.assertEqual(self.imp(t, self.draft, []).status_code, 400)
        self.assertEqual(self.imp(t, self.draft, [Q("q%d xxxx" % i) for i in range(201)]).status_code, 400)
        self.assertEqual(t.post("/teacher/hybrid/import/%d" % self.draft, data="nope", headers={"X-CSRFToken": CSRF}).status_code, 400)
        j = self.imp(t, self.draft, [Q("x" * 4001), Q("Long option?", options={"A": "1", "B": "y" * 1001, "C": "3", "D": "4"}),
                                     Q("Missing option?", options={"A": "1", "B": "2", "C": "3"}), Q("Lowercase answer ok?", "d")]).get_json()
        self.assertEqual((j["added"], j["rejected"]), (1, 3))
        self.assertEqual(self.q("SELECT correct_option FROM questions WHERE question_text='Lowercase answer ok?'")[0]["correct_option"], "D")
        j = self.imp(t, self.draft, [Q("Marks out of range?", "A")], marks=5000).get_json()
        self.assertEqual(self.q("SELECT marks FROM questions WHERE question_text='Marks out of range?'")[0]["marks"], 1)

    def test_13_existing_my_questions_and_workspace_still_work(self):
        t = self.teacher()
        for url in ("/teacher/bank/questions", "/teacher/bank/questions/new", "/teacher/dashboard"):
            self.assertEqual(t.get(url).status_code, 200, url)

    # ---- AI-generated questions (Hybrid Question Maker "generated-questions") ---------------------------------------------------
    def test_14_bank_page_has_the_ai_generated_tab_with_every_filter(self):
        html = self.teacher().get("/teacher/hybrid/bank").get_data(as_text=True)
        for needle in ("js/hybrid_generated.js", 'id="hqg-class"', 'id="hqg-subject"', 'id="hqg-chapter"', 'id="hqg-set"', 'id="hqg-diff"',
                       'id="hqg-from"', 'id="hqg-to"', 'id="hqg-by"', 'id="hqg-test"', "Draft test", "js/hybrid_bank.js"):
            self.assertIn(needle, html)
        self.assertNotIn("Published test", html.split('id="hqg-test"', 1)[1].split("</select>", 1)[0])      # only draft tests can be chosen
        self.assertEqual(html.count('value="10">Difficulty 10'), 1)

    def test_15_generated_question_payload_maps_options_and_keeps_order_and_marks(self):
        t = self.teacher()
        qs = [Q("একটি বর্গক্ষেত্রের বাহু ৪ সেমি হলে ক্ষেত্রফল কত?", "C", options={"A": "৮ বর্গ সেমি", "B": "১২ বর্গ সেমি", "C": "১৬ বর্গ সেমি", "D": "২০ বর্গ সেমি"}),
              Q("2x + 3 = 11 হলে x এর মান কত?", "A", options={"A": "4", "B": "-4", "C": "7", "D": "1/4"}),
              Q("৫০০ টাকার ১০% কত?", "D", options={"A": "৫০ টাকা", "B": "৫ টাকা", "C": "৫০০ টাকা", "D": "৫০ টাকা (সুদ)"})]
        j = self.imp(t, self.draft, qs, marks=2).get_json()
        self.assertEqual((j["added"], j["rejected"], j["skipped"]), (3, 0, 0), j)
        rows = self.q("SELECT * FROM questions WHERE test_id=? AND question_text IN (?,?,?) ORDER BY sort_order, id", self.draft, *[x["question_text"] for x in qs])
        self.assertEqual([(r["option_a"], r["option_b"], r["option_c"], r["option_d"], r["correct_option"], r["marks"]) for r in rows],
                         [("৮ বর্গ সেমি", "১২ বর্গ সেমি", "১৬ বর্গ সেমি", "২০ বর্গ সেমি", "C", 2), ("4", "-4", "7", "1/4", "A", 2),
                          ("৫০ টাকা", "৫ টাকা", "৫০০ টাকা", "৫০ টাকা (সুদ)", "D", 2)])
        orders = [r["sort_order"] for r in rows]
        self.assertEqual(orders, sorted(orders))
        self.assertEqual(len(set(orders)), 3)

    def test_16_failure_inside_the_import_rolls_everything_back(self):
        t = self.teacher()
        n_bank = len(self.q("SELECT id FROM bank_questions"))
        n_q = len(self.q("SELECT id FROM questions WHERE test_id=?", self.draft))
        with mock.patch("backend.services.question_library.import_into_test", side_effect=RuntimeError("boom")):
            r = self.imp(t, self.draft, [Q("Rollback probe one", "A"), Q("Rollback probe two", "B")])
        self.assertEqual(r.status_code, 500)
        self.assertEqual(len(self.q("SELECT id FROM bank_questions")), n_bank)                     # the bank rows made before the failure are gone too
        self.assertEqual(len(self.q("SELECT id FROM questions WHERE test_id=?", self.draft)), n_q)
        self.assertEqual(self.imp(t, self.draft, [Q("Rollback probe one", "A")]).get_json()["added"], 1)   # and the same question can be added afterwards


if __name__ == "__main__":
    unittest.main()

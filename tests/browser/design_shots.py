# -*- coding: utf-8 -*-
"""Visual check for the Phase 3 redesign: boots a TEMPORARY copy of the project (throw-away DB, never database.db),
seeds realistic data (long Bengali/English student names, avatars, tests, attempts, notices, doubts, chat),
and saves screenshots of the important public / student / teacher / chat / exam pages.

External CDNs are not reachable in a sandbox, so Font Awesome and the Inter / Noto Sans Bengali fonts are served
from a local folder (ASSET_DIR, default /home/claude/assets/node_modules) through request routing. If the folder
is missing the pages still render, only with fallback icons/fonts.

    OUT=/tmp/shots_after python tests/browser/design_shots.py
    OUT=/tmp/shots_before WIDTHS=390,1366 THEMES=light python tests/browser/design_shots.py
"""
import base64, os, sys, threading, unittest, sqlite3
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE)))
from appcase import AppCase, CSRF, q_item  # noqa: E402

PORT = int(os.environ.get("SHOT_PORT", "5093"))
OUT = os.environ.get("OUT", "/tmp/shots")
WIDTHS = [int(x) for x in os.environ.get("WIDTHS", "390,1366").split(",")]
THEMES = os.environ.get("THEMES", "light,dark").split(",")
ONLY = [x for x in os.environ.get("ONLY", "").split(",") if x]
ASSETS = os.environ.get("ASSET_DIR", "/home/claude/assets/node_modules")

AVATAR_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" viewBox="0 0 400 400">'
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#7c93ff"/>'
    '<stop offset="1" stop-color="#b78cff"/></linearGradient></defs><rect width="400" height="400" fill="url(#g)"/>'
    '<circle cx="200" cy="155" r="70" fill="#fff" opacity=".92"/><path d="M60 400c0-92 62-150 140-150s140 58 140 150z" fill="#fff" opacity=".92"/></svg>'
)


CONTRAST_JS = r"""() => {
  const parse = c => { const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null; const p = m[1].split(',').map(x => parseFloat(x)); return {r:p[0],g:p[1],b:p[2],a:p.length>3?p[3]:1}; };
  const lum = c => { const f = v => { v/=255; return v<=0.03928? v/12.92 : Math.pow((v+0.055)/1.055,2.4); }; return 0.2126*f(c.r)+0.7152*f(c.g)+0.0722*f(c.b); };
  const over = (top, bot) => ({r: top.r*top.a+bot.r*(1-top.a), g: top.g*top.a+bot.g*(1-top.a), b: top.b*top.a+bot.b*(1-top.a), a:1});
  const bgOf = el => { const stack=[]; for (let e=el; e; e=e.parentElement) { const cs=getComputedStyle(e); if (cs.backgroundImage && cs.backgroundImage!=='none') return null; const c=parse(cs.backgroundColor); if (c && c.a>0) { stack.push(c); if (c.a>=1) break; } }
    let base={r:255,g:255,b:255,a:1}; for (let i=stack.length-1;i>=0;i--) base=over(stack[i],base); return base; };
  const out=[]; const seen=new Set();
  const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  while (w.nextNode()) { const n=w.currentNode; if(!n.textContent.trim()) continue; const el=n.parentElement; if(!el||seen.has(el)) continue; seen.add(el);
    const cs=getComputedStyle(el); if(cs.visibility==='hidden'||cs.display==='none'||parseFloat(cs.opacity)===0) continue; const r=el.getBoundingClientRect(); if(r.width<2||r.height<2) continue;
    if (el.closest('[hidden],.amc-pop-back,script,style,noscript')) continue;
    const fg=parse(cs.color); const bg=bgOf(el); if(!fg||!bg) continue; const f=fg.a<1?over(fg,bg):fg;
    const L1=lum(f),L2=lum(bg); const ratio=(Math.max(L1,L2)+0.05)/(Math.min(L1,L2)+0.05);
    const size=parseFloat(cs.fontSize), bold=parseInt(cs.fontWeight)>=700; const need=(size>=24||(size>=18.66&&bold))?3:4.5;
    if (ratio<need) out.push({t:n.textContent.trim().slice(0,30), ratio:Math.round(ratio*100)/100, cls:(el.className&&el.className.toString().slice(0,40))||el.tagName, fg:cs.color, bg:'rgb('+[bg.r,bg.g,bg.b].map(Math.round)+')'}); }
  const over2 = document.documentElement.scrollWidth - document.documentElement.clientWidth;
  return {low: out, hscroll: over2};
}"""

LONG_NAME = "অর্ণব অধিকারী মুখোপাধ্যায় চট্টোপাধ্যায়"


def font_css():
    """Local replacement for the Google Fonts + Font Awesome stylesheets."""
    def b64(p):
        with open(p, "rb") as f:
            return base64.b64encode(f.read()).decode()
    css = []
    fi = os.path.join(ASSETS, "@fontsource/inter/files")
    fb = os.path.join(ASSETS, "@fontsource/noto-sans-bengali/files")
    for w in (400, 500, 600, 700, 800):
        p = os.path.join(fi, "inter-latin-%d-normal.woff2" % w)
        if os.path.exists(p):
            css.append("@font-face{font-family:'Inter';font-weight:%d;src:url(data:font/woff2;base64,%s) format('woff2');}" % (w, b64(p)))
    for w in (400, 600, 700):
        p = os.path.join(fb, "noto-sans-bengali-bengali-%d-normal.woff2" % w)
        if os.path.exists(p):
            css.append("@font-face{font-family:'Noto Sans Bengali';font-weight:%d;src:url(data:font/woff2;base64,%s) format('woff2');unicode-range:U+0980-09FF,U+200C-200D,U+0964-0965;}" % (w, b64(p)))
    return "\n".join(css)


def fa_css():
    base = os.path.join(ASSETS, "@fortawesome/fontawesome-free")
    p = os.path.join(base, "css/all.min.css")
    if not os.path.exists(p):
        return ""
    css = open(p, encoding="utf-8").read()
    wf = os.path.join(base, "webfonts")
    for n in os.listdir(wf):
        if n.endswith(".woff2"):
            css = css.replace("../webfonts/" + n, "data:font/woff2;base64," + base64.b64encode(open(os.path.join(wf, n), "rb").read()).decode())
    return css


class Shots(AppCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from werkzeug.serving import make_server
        cls.srv = make_server("127.0.0.1", PORT, cls.app, threaded=True)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        super().tearDownClass()

    # ------------------------------------------------------------ seed
    def seed(self):
        c = sqlite3.connect(self.db)
        c.row_factory = sqlite3.Row
        now = datetime.now()
        iso = now.isoformat(timespec="seconds")
        cols = [r[1] for r in c.execute("PRAGMA table_info(students)")]
        # main student gets a very long Bengali name + avatar to stress the identity header
        c.execute("UPDATE students SET name=?, roll='12' WHERE id=?", (LONG_NAME, self.stu))
        if "profile_image_url" in cols:
            c.execute("UPDATE students SET profile_image_url=? WHERE id=?", ("https://res.cloudinary.com/demo/image/upload/avatar-main.png", self.stu))
        names = [("Riya Sen", "TEN"), ("Ayan Das", "TEN"), ("Sneha Mondal", "NINE"), ("Rahul Ghosh", "TEN"), ("Moumita Bhattacharya", "TWELVE")]
        self.other_ids = []
        for i, (n, cl) in enumerate(names):
            sid = c.execute("INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version)"
                            " VALUES (?,?,?,?,?,?,1,?,0,0)", (n, cl, str(i + 2), "u%d@t.local" % i, "90000000%02d" % i, "x", iso)).lastrowid
            self.other_ids.append(sid)
        c.commit(); c.close()
        self.t, self.tid = self.published_test("Algebra Unit Test", n=5)
        _, self.tid2 = self.published_test("Trigonometry Practice", n=4)
        # real student flow: submit Algebra (answers: Q1 right, Q2 wrong) so Result / Leaderboard / teacher Results have data
        import json as _json
        qids = [r["id"] for r in self.q("SELECT id FROM questions WHERE test_id=? ORDER BY id", self.tid)]
        cl = self.student()
        self.post(cl, "/test/%d/continue" % self.tid); self.post(cl, "/test/%d/start" % self.tid)
        ans = {"q_%d" % qids[0]: {"v": "A", "t": 4000}, "q_%d" % qids[1]: {"v": "B", "t": 7000}}
        self.post(cl, "/test/%d/submit" % self.tid, {"answers_json": _json.dumps(ans)})
        # a real conversation between the main student and Riya (text both ways + a reply)
        import uuid as _uuid
        self.chat_cl = self.student_cl()
        r = self.chat_cl.post("/api/chat/start", json={"student_id": self.other_ids[0]}, headers={"X-CSRFToken": CSRF})
        self.cid = r.get_json()["data"]["conversation_id"]
        riya = self.app.test_client()
        with riya.session_transaction() as s:
            s.update(student_id=self.other_ids[0], student_name="Riya Sen", student_class="TEN", sv=0, _csrf_token=CSRF)
        def say(cl, body, reply=None):
            d = {"uuid": str(_uuid.uuid4()), "body": body}
            if reply: d["reply_to"] = reply
            return cl.post("/api/chat/c/%d/messages" % self.cid, json=d, headers={"X-CSRFToken": CSRF}).get_json()["data"]["message"]
        m1 = say(riya, "Did you finish the quadratic equations worksheet?")
        say(self.chat_cl, "Almost! Stuck on question 7 about the discriminant.")
        say(riya, "Use b^2 - 4ac. If it is negative there are no real roots.", reply=m1.get("id"))
        say(self.chat_cl, "That makes sense, thank you so much!")
        say(riya, "Anytime. Test tomorrow, good luck!")
        riya.post("/api/chat/c/%d/seen" % self.cid, json={}, headers={"X-CSRFToken": CSRF})
        # confirm page state (session flag lives in this cookie) for Trigonometry
        self.cl_confirm = self.student_cl()
        self.post(self.cl_confirm, "/test/%d/continue" % self.tid2)
        c = sqlite3.connect(self.db)
        self.d_wait = c.execute("INSERT INTO doubts (student_id,subject,chapter,topic,question,created_at) VALUES (?,?,?,?,?,?)",
                                (self.stu, "Maths", "Quadratic Equations", "Discriminant", "How do I find the roots of $x^2-5x+6=0$ without factoring?", iso)).lastrowid
        c.commit(); c.close()

    def cookie(self, cl):
        k = cl.get_cookie("session")
        return {"name": "session", "value": k.value, "url": "http://127.0.0.1:%d" % PORT}

    def student_cl(self):
        cl = self.student()
        with cl.session_transaction() as s:
            s["student_name"] = LONG_NAME
            s["student_avatar"] = "https://res.cloudinary.com/demo/image/upload/avatar-main.png"
        return cl

    # ------------------------------------------------------------ run
    def test_shots(self):
        from playwright.sync_api import sync_playwright
        self.seed()
        os.makedirs(OUT, exist_ok=True)
        stu, tea = self.cookie(self.student_cl()), self.cookie(self.teacher())
        stu_confirm = self.cookie(self.cl_confirm)
        # in-progress exam (own student client so it does not disturb the confirm cookie)
        cl_exam = self.app.test_client()
        with cl_exam.session_transaction() as s:
            s.update(student_id=self.other_ids[1], student_name="Ayan Das", student_class="TEN", sv=0, _csrf_token=CSRF)
        self.post(cl_exam, "/test/%d/continue" % self.tid2); self.post(cl_exam, "/test/%d/start" % self.tid2)
        stu_exam = self.cookie(cl_exam)
        pages = {
            "public": (None, ["/", "/login", "/register", "/teacher/login", "/contact", "/download", "/forgot-password"]),
            "student": (stu, ["/chat/%d" % self.cid, "/dashboard", "/notes", "/chat", "/profile", "/settings", "/doubts", "/doubts/new", "/doubts/%d" % self.d_wait,
                              "/test/%d" % self.tid, "/test/%d/leaderboard" % self.tid]),
            "student-test": (stu, ["/test/%d/result" % self.tid]),
            "student-confirm": (stu_confirm, ["/test/%d/confirm" % self.tid2]),
            "student-exam": (stu_exam, ["/test/%d/exam" % self.tid2]),
            "teacher": (tea, ["/teacher/dashboard", "/teacher/students", "/teacher/tests", "/teacher/tests/create", "/teacher/doubts",
                              "/teacher/announcements", "/teacher/tests/%d/results" % self.tid,
                              "/teacher/studio/workspace", "/teacher/studio/tests/%d/questions" % self.tid, "/teacher/studio/library",
                              "/teacher/bank/questions", "/teacher/bank/questions/new", "/teacher/bank/images",
                              "/teacher/tests/%d/review" % self.tid, "/teacher/tests/%d/settings" % self.tid,
                              "/teacher/tests/%d/questions" % self.tid, "/teacher/hybrid/bank", "/teacher/students/admit",
                              "/teacher/notes/upload", "/teacher/contacts", "/teacher/activity", "/teacher/login-activity", "/teacher/cleanup",
                              "/teacher/tests/%d/result/1" % self.tid]),
        }
        fa, fonts = fa_css(), font_css()
        failures = []
        with sync_playwright() as p:
            b = p.chromium.launch()
            for role, (ck, paths) in pages.items():
                for theme in THEMES:
                    for W in WIDTHS:
                        ctx = b.new_context(viewport={"width": W, "height": 800 if W < 700 else 900}, device_scale_factor=1,
                                            has_touch=W < 700, is_mobile=W < 700, color_scheme=theme)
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
                                return route.fulfill(status=200, content_type="image/svg+xml", body=AVATAR_SVG)
                            return route.abort()
                        ctx.route("**/*", handler)
                        for path in paths:
                            name = "%s_%s_%s_%d" % (role, path.strip("/").replace("/", "_") or "home", theme, W)
                            if ONLY and not any(o in name for o in ONLY):
                                continue
                            pg = ctx.new_page()
                            try:
                                r = pg.goto("http://127.0.0.1:%d%s" % (PORT, path), wait_until="domcontentloaded", timeout=20000)
                                pg.wait_for_timeout(500)
                                if os.environ.get("KEEP_POPUP") != "1":
                                    pg.add_style_tag(content=".amc-pop-back{display:none!important}")
                                if os.environ.get("PROBE"):
                                    print("PROBE", name, pg.evaluate(os.environ["PROBE"]))
                                if os.environ.get("AUDIT") == "1" and role != "teacher":
                                    res = pg.evaluate(CONTRAST_JS)
                                    if res["hscroll"] > 1:
                                        failures.append("%s HSCROLL +%dpx" % (name, res["hscroll"]))
                                    for x in res["low"][:12]:
                                        failures.append("%s LOW %s %s fg=%s bg=%s '%s'" % (name, x["ratio"], x["cls"], x["fg"], x["bg"], x["t"]))
                                if r and r.status >= 400:
                                    failures.append("%s HTTP %d" % (name, r.status))
                                pg.screenshot(path=os.path.join(OUT, name + ".png"), full_page=True)
                            except Exception as e:  # noqa: BLE001
                                failures.append("%s EXC %s" % (name, str(e)[:120]))
                            pg.close()
                        ctx.close()
            b.close()
        print("\n".join(failures) if failures else "all screenshots taken")


if __name__ == "__main__":
    unittest.main(verbosity=1)

# -*- coding: utf-8 -*-
"""Real-browser layout checks (Chromium via Playwright) on small Android-sized screens. Skipped when Playwright or
Chromium is not installed. Checks: no sideways scrolling, nothing important pushed off-screen, AI name not truncated,
input row and Minimise / Close always reachable."""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import sqlite3  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from werkzeug.security import generate_password_hash  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

from appcase import AppCase, CSRF  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
    HAVE_PW = True
except Exception:          # noqa: BLE001
    HAVE_PW = False

SHOTS = _os.environ.get("LAYOUT_SHOTS", "")           # set to a folder to keep screenshots
SIZES = ((360, 640), (320, 568), (412, 915))


@unittest.skipUnless(HAVE_PW, "Playwright is not installed")
class MobileLayout(AppCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        c = sqlite3.connect(cls.db)
        cls.peer = c.execute(
            "INSERT INTO students (name,class_name,roll,email,mobile,password_hash,is_verified,registered_at,is_blocked,session_version) "
            "VALUES ('অর্ণব অধিকারী','TEN','5','p@l.local','1',?,1,'2026-01-01',0,0)", (generate_password_hash("x"),)).lastrowid
        cls.cid = c.execute("INSERT INTO chat_conversations (user_low,user_high,last_message_at,created_at) VALUES (?,?,?,?)",
                            (min(cls.stu, cls.peer), max(cls.stu, cls.peer), "2026-01-02 10:00:00", "2026-01-01")).lastrowid
        for i, (sender, body, kind) in enumerate(((cls.peer, "Hello! A very long message that should wrap nicely inside the bubble without any sideways scrolling at all " * 2, "text"),
                                                   (cls.stu, "Fine, thanks", "text"))):
            c.execute("INSERT INTO chat_messages (conversation_id,sender_id,body,client_uuid,created_at,updated_at,kind,status) VALUES (?,?,?,?,?,?,?,?)",
                      (cls.cid, sender, body, "layout-uuid-%d-abcdef" % i, "2026-01-02 10:0%d:00" % i, "2026-01-02 10:0%d:00" % i, kind, "seen"))
        c.commit(); c.close()
        cls.server = make_server("127.0.0.1", 0, cls.app, threaded=True)
        cls.port = cls.server.server_port
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.server.shutdown()
        super().tearDownClass()

    def page(self, w, h):
        cl = self.app.test_client()
        with cl.session_transaction() as s:
            s.update(student_id=self.stu, student_name="Sam", student_class="TEN", sv=0, _csrf_token=CSRF)
        cookie = cl.get_cookie("session")
        ctx = self.browser.new_context(viewport={"width": w, "height": h}, is_mobile=True, has_touch=True, device_scale_factor=2)
        ctx.add_cookies([{"name": "session", "value": cookie.value, "url": "http://127.0.0.1:%d" % self.port}])
        pg = ctx.new_page()
        # external CDNs (fonts, icons, KaTeX) are not needed for layout and may be unreachable
        pg.route("**/*", lambda r: r.abort() if not r.request.url.startswith("http://127.0.0.1") else r.continue_())
        self.addCleanup(ctx.close)
        return pg

    def go(self, pg, path):
        pg.goto("http://127.0.0.1:%d%s" % (self.port, path), wait_until="domcontentloaded")
        pg.wait_for_timeout(400)

    def shot(self, pg, name, w, h):
        if SHOTS:
            _os.makedirs(SHOTS, exist_ok=True)
            pg.screenshot(path=_os.path.join(SHOTS, "%s-%dx%d.png" % (name, w, h)))

    def no_sideways_scroll(self, pg, label):
        sw = pg.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
        self.assertLessEqual(sw[0], sw[1] + 1, "%s scrolls sideways (%s)" % (label, sw))

    # ---------------------------------------------------------------- pages
    def test_01_key_pages_do_not_scroll_sideways(self):
        for w, h in SIZES:
            for path in ("/dashboard", "/settings", "/profile", "/doubts/new", "/chat", "/chat/%d" % self.cid):
                pg = self.page(w, h)
                self.go(pg, path)
                self.no_sideways_scroll(pg, "%s at %dx%d" % (path, w, h))
                self.shot(pg, path.strip("/").replace("/", "_") or "home", w, h)

    # ---------------------------------------------------------------- AI widget
    def open_widget(self, pg):
        with mock.patch("backend.ai.provider.is_enabled", return_value=True), \
             mock.patch("backend.ai.provider.student_choices", return_value=[
                 {"id": "hello", "label": "Hello AI"}, {"id": "gpt_oss", "label": "GPT_OSS"}, {"id": "qwen", "label": "Qwen"}]):
            self.go(pg, "/dashboard")
            pg.click(".aiw-fab")
            pg.wait_for_selector(".aiw-panel.open")
            pg.wait_for_selector(".aiw-model")
            pg.wait_for_timeout(300)

    def test_02_ai_widget_fits_and_controls_are_reachable(self):
        for w, h in SIZES:
            pg = self.page(w, h)
            self.open_widget(pg)
            r = pg.evaluate("""() => {
                const box = s => { const e = document.querySelector(s); if (!e) return null; const b = e.getBoundingClientRect(); return {l:b.left,t:b.top,r:b.right,b:b.bottom,w:b.width,h:b.height,sw:e.scrollWidth,cw:e.clientWidth}; };
                const out = {vw: innerWidth, vh: innerHeight, panel: box('.aiw-panel'), title: box('.aiw-title'), form: box('.aiw-form'),
                             input: box('.aiw-form textarea'), send: box('.aiw-send'), model: box('.aiw-model')};
                out.actions = [...document.querySelectorAll('.aiw-actions .aiw-ib')].map(e => { const b = e.getBoundingClientRect(); return {l:b.left,r:b.right,t:b.top,b:b.bottom,w:b.width,h:b.height, label:e.getAttribute('aria-label')}; });
                out.warning = /review these chats|share passwords/i.test(document.querySelector('.aiw-panel').textContent);
                return out;
            }""")
            lab = "%dx%d" % (w, h)
            p = r["panel"]
            self.assertGreaterEqual(p["l"], 0, lab); self.assertLessEqual(p["r"], r["vw"] + 0.5, lab)
            self.assertGreaterEqual(p["t"], 0, lab); self.assertLessEqual(p["b"], r["vh"] + 0.5, lab)
            self.assertLessEqual(r["title"]["sw"], r["title"]["cw"] + 1, "AI name is cut off at " + lab)
            self.assertGreaterEqual(r["title"]["w"], 80, lab)
            self.assertEqual([a["label"] for a in r["actions"]], ["Chat history", "New chat", "Full screen", "Minimize", "Close"])
            for a in r["actions"]:
                self.assertGreaterEqual(a["l"], p["l"] - 0.5, lab); self.assertLessEqual(a["r"], p["r"] + 0.5, lab)
                self.assertGreaterEqual(a["w"], 32, lab); self.assertGreaterEqual(a["h"], 32, lab)         # touch size
            self.assertLessEqual(r["form"]["b"], r["vh"] + 0.5, "input row off-screen at " + lab)
            self.assertGreaterEqual(r["input"]["h"], 40, lab)
            self.assertGreaterEqual(r["send"]["w"], 40, lab)
            self.assertLessEqual(r["model"]["r"], p["r"], lab)
            self.assertFalse(r["warning"], lab)
            self.no_sideways_scroll(pg, "dashboard with open widget at " + lab)
            self.shot(pg, "ai-widget", w, h)

    def test_03_ai_widget_close_and_minimise_work_with_touch(self):
        pg = self.page(360, 640)
        self.open_widget(pg)
        pg.tap('.aiw-actions [aria-label="Minimize"]')
        self.assertTrue(pg.evaluate("document.querySelector('.aiw-panel').classList.contains('min')"))
        h = pg.evaluate("document.querySelector('.aiw-panel').getBoundingClientRect().height")
        self.assertLess(h, 120)
        pg.tap(".aiw-id")
        self.assertFalse(pg.evaluate("document.querySelector('.aiw-panel').classList.contains('min')"))
        pg.tap('.aiw-actions [aria-label="Close"]')
        self.assertFalse(pg.evaluate("document.querySelector('.aiw-panel').classList.contains('open')"))

    def test_04_long_messages_and_wide_math_do_not_break_the_widget(self):
        pg = self.page(320, 568)
        self.open_widget(pg)
        pg.evaluate("""() => { const log = document.querySelector('.aiw-log');
            const m = document.createElement('div'); m.className = 'aiw-msg aiw-bot'; m.textContent = 'x'.repeat(400) + ' ' + 'verylongwordwithoutspaces'.repeat(10);
            log.appendChild(m); }""")
        pg.wait_for_timeout(100)
        self.assertLessEqual(pg.evaluate("document.querySelector('.aiw-log').scrollWidth - document.querySelector('.aiw-log').clientWidth"), 1)

    # ---------------------------------------------------------------- chat screen
    def test_05_chat_room_fits_and_composer_is_visible(self):
        for w, h in SIZES:
            pg = self.page(w, h)
            self.go(pg, "/chat/%d" % self.cid)
            pg.wait_for_selector("#roomItems .msg")
            r = pg.evaluate("""() => { const b = s => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return {t:r.top,b:r.bottom,l:r.left,r:r.right,w:r.width,h:r.height}; };
                return {vh: innerHeight, vw: innerWidth, composer: b('.composer'), attach: b('#roomAttachBtn'), send: b('#roomSend'), text: b('#roomText'),
                        msgs: [...document.querySelectorAll('#roomItems .msg')].map(e => { const r = e.getBoundingClientRect(); return {l:r.left,r:r.right}; }),
                        items: (() => { const e = document.querySelector('#roomItems'); return {sw:e.scrollWidth, cw:e.clientWidth}; })()}; }""")
            lab = "%dx%d" % (w, h)
            self.assertLessEqual(r["composer"]["b"], r["vh"] + 0.5, "composer below the screen at " + lab)
            self.assertGreaterEqual(r["attach"]["w"], 36, lab); self.assertGreaterEqual(r["send"]["w"], 36, lab)
            self.assertGreater(r["text"]["w"], 80, lab)
            for m in r["msgs"]:
                self.assertGreaterEqual(m["l"], 0, lab); self.assertLessEqual(m["r"], r["vw"] + 0.5, lab)
            self.assertLessEqual(r["items"]["sw"], r["items"]["cw"] + 1, lab)
            self.shot(pg, "chat-room", w, h)

    def test_06_settings_sections_and_forms_fit(self):
        for w, h in SIZES:
            pg = self.page(w, h)
            self.go(pg, "/settings")
            bad = pg.evaluate("""() => [...document.querySelectorAll('.set-card, .set-card input, .set-card select, .set-card button')]
                .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && (r.right > innerWidth + 0.5 || r.left < -0.5); }).map(e => e.tagName + '.' + e.className)""")
            self.assertEqual(bad, [], "%dx%d" % (w, h))
            self.shot(pg, "settings", w, h)


if __name__ == "__main__":
    unittest.main()

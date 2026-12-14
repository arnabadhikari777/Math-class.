# -*- coding: utf-8 -*-
"""Real-browser audit of the redesigned Teacher "Tests & Questions" interface (Playwright / Chromium).

Runs on a TEMPORARY copy of the project with a throw-away database (Cloudinary is faked inside the server process).
It walks the whole teacher workflow on a phone-sized screen (390 px, touch) and checks the desktop layout afterwards:
create test -> add questions (with image) -> preview / reorder / edit / save to My Questions / delete -> import ->
review -> publish -> pause / resume / notify / unpublish -> results -> image library -> delete / restore.
Every visited page is also checked for horizontal overflow and JavaScript errors.

    python tests/browser/teacher_redesign_audit.py
"""
import base64, os, shutil, subprocess, sys, tempfile, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PORT = 5078
BASE = "http://127.0.0.1:%d" % PORT
tmp = tempfile.mkdtemp(prefix="redesign-")
proj = os.path.join(tmp, "p")
shutil.copytree(ROOT, proj, ignore=shutil.ignore_patterns("backups", ".secret_key", "__pycache__", ".env", "database.db", "tests"))
LAUNCH = '''
import itertools
from unittest import mock
n = itertools.count(1)
def fake(url, data=None, files=None, timeout=None):
    if url.endswith("/destroy"):
        return mock.Mock(status_code=200, json=lambda: {"result": "ok"})
    i = next(n)
    return mock.Mock(status_code=200, json=lambda: {"secure_url": "http://127.0.0.1:%d/static/icons/icon-192.png?v=%%d" %% i, "public_id": "fake/%%d" %% i, "width": 192, "height": 192, "bytes": 5000, "format": "png"})
import backend.services.image_store as st
st.requests.post = fake
from backend.bootstrap import app
app.run(host="127.0.0.1", port=%d, debug=False, use_reloader=False)
''' % (PORT, PORT)
env = dict(os.environ, FLASK_DEBUG="1", FORCE_HTTPS="0", LOCAL_OTP_MODE="console", SECRET_KEY="browser-test",
           TEACHER_USERNAME="sir", TEACHER_PASSWORD="TeacherPass123", CLOUDINARY_CLOUD_NAME="demo",
           CLOUDINARY_API_KEY="123456789012345", CLOUDINARY_API_SECRET="s", PYTHONUNBUFFERED="1")
shutil.copy(os.path.join(ROOT, "tests", "fixtures", "legacy_007_schema_only.db"), os.path.join(proj, "database.db"))
log = open(os.path.join(tmp, "server.log"), "w+")
srv = subprocess.Popen([sys.executable, "-c", LAUNCH], cwd=proj, env=env, stdout=log, stderr=subprocess.STDOUT)
results, js_errors, overflow = [], [], []
SHOTS = os.path.join(ROOT, "tests", "browser", "screenshots")
os.makedirs(SHOTS, exist_ok=True)


def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (" - " + str(extra) if extra and not cond else ""))


def step(name, fn):
    try:
        fn()
    except Exception as e:                      # one broken step must not hide the others
        check(name, False, "%s: %s" % (type(e).__name__, str(e).splitlines()[0][:200]))


def amc_confirm(p):
    p.wait_for_selector(".amc-dlg-actions .btn", timeout=5000)
    p.click(".amc-dlg-actions .btn >> nth=1")


def cf_confirm(p):
    p.wait_for_selector("#cfBack.on", timeout=5000)
    p.click("#cfOk")


try:
    for _ in range(60):
        try:
            urllib.request.urlopen(BASE + "/login", timeout=1); break
        except Exception:
            time.sleep(0.5)
    from playwright.sync_api import sync_playwright
    png = os.path.join(tmp, "a.png")
    open(png, "wb").write(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        phone = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        p = phone.new_page()
        p.on("pageerror", lambda e: js_errors.append(str(e)[:200]))
        p.on("console", lambda m: js_errors.append(m.text[:200]) if m.type == "error" and "Failed to load resource" not in m.text and "net::ERR" not in m.text else None)

        def visit(url, shot=None):
            p.goto(BASE + url if url.startswith("/") else url)
            p.wait_for_load_state("networkidle")
            w = p.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
            if w[0] > w[1] + 1:
                overflow.append("%s (%d > %d)" % (url, w[0], w[1]))
            if shot:
                p.screenshot(path=os.path.join(SHOTS, "redesign_%s.png" % shot), full_page=True)

        # ───────── login + create ─────────
        p.goto(BASE + "/teacher/login"); p.fill("input[name=username]", "sir"); p.fill("input[name=password]", "TeacherPass123")
        p.click("button[type=submit]"); p.wait_for_url("**/teacher/dashboard")
        visit("/teacher/dashboard", "m_dashboard")
        check("dashboard: bottom bar has Tests + Questions", p.is_visible(".bottom-nav >> text=Tests") and p.is_visible(".bottom-nav >> text=Questions"))

        visit("/teacher/tests", "m_tests_empty")
        check("empty Tests page shows the empty state + create button", p.is_visible(".tq-empty") and p.is_visible("text=Create a New Test"))

        visit("/teacher/tests/create", "m_create")
        check("create page shows progress steps (step 1 current)", p.locator(".tq-steps li.current").inner_text().strip().endswith("Details"))

        def create(title):
            p.goto(BASE + "/teacher/tests/create")
            p.fill("input[name=title]", title); p.fill("input[name=subject]", "Maths")
            p.select_option("select[name=class_name]", index=1); p.fill("input[name=duration_minutes]", "20")
            p.click("button:has-text('Create Draft')"); p.wait_for_url("**/teacher/studio/tests/*/questions")
            return p.url.split("/tests/")[1].split("/")[0]

        tid1 = create("Algebra Test 1")
        check("create lands in the Test Workspace of that test", "Algebra Test 1" in p.inner_text("#wsHead"))
        check("workspace shows steps with Questions current", p.locator(".tq-steps li.current").inner_text().strip().endswith("Questions"))
        check("empty draft test opens on the Add Questions panel", p.is_visible("#blocks") and not p.is_visible("#tqQuestions"))
        p.screenshot(path=os.path.join(SHOTS, "redesign_m_workspace_add.png"), full_page=True)

        # ───────── add questions (with an uploaded image) ─────────
        def add_questions():
            p.click("#blocks .pick"); p.click(".ip-tab[data-tab=up]")
            p.set_input_files("#ipFile", [png]); p.wait_for_selector(".ip-card.ip-new", timeout=15000)
            p.screenshot(path=os.path.join(SHOTS, "redesign_m_picker.png"))
            p.click(".ip-card.ip-new >> nth=0")
            blk = p.locator("#blocks .sq-block").nth(0)
            blk.locator(".f-text").fill("Figure question")
            for k in "abcd": blk.locator(".f-" + k).fill("opt " + k)
            p.click("#addBtn")
            blk2 = p.locator("#blocks .sq-block").nth(1)
            blk2.locator(".f-text").fill("Second question")
            for k in "abcd": blk2.locator(".f-" + k).fill("two " + k)
            blk2.locator(".f-correct").select_option("C")
            p.click("#saveBtn"); p.wait_for_selector("#tqQuestions .tq-q", timeout=10000)
        step("add questions", add_questions)
        check("both questions saved and shown in the list", p.locator("#tqQuestions .tq-q").count() == 2)
        check("question numbering keeps '1. text' format", "1. Figure question" in p.inner_text("#tqQuestions"))
        check("tab bar lists Import from My Questions", p.is_visible(".tq-tabs >> text=Import from My Questions"))
        p.screenshot(path=os.path.join(SHOTS, "redesign_m_workspace_list.png"), full_page=True)

        def preview():
            p.click("[data-tq-preview]")
            check("preview mode hides actions", p.locator("#tqQuestions.is-preview").count() == 1 and not p.is_visible(".tq-q-actions >> nth=0"))
            p.click("[data-tq-preview]")
            check("preview toggles back to editing", p.locator("#tqQuestions.is-preview").count() == 0)
        step("preview toggle", preview)

        def reorder():
            p.click("#tqQuestions .tq-q >> nth=0 >> [aria-label^='Move question 1 down']"); p.wait_for_load_state("networkidle")
            check("reorder moves a question down", p.locator("#tqQuestions .tq-qtext").first.inner_text().startswith("1. Second question"), p.locator("#tqQuestions .tq-qtext").first.inner_text())
        step("reorder", reorder)

        def edit():
            p.click("#tqQuestions .tq-q >> nth=1 >> text=Edit"); p.wait_for_url("**/question*/edit*") if False else p.wait_for_selector("#qeText")
            visit(p.url, "m_question_edit")
            p.fill("#qeText", "Figure question EDITED"); p.click("button:has-text('Save changes')"); p.wait_for_selector("#tqQuestions")
            check("edit question saves", "Figure question EDITED" in p.inner_text("#tqQuestions"))
        step("edit", edit)

        def more_menu():
            p.click("#tqQuestions .tq-q >> nth=1 >> summary")
            pop = p.locator("#tqQuestions .tq-q >> nth=1 >> .tq-pop")
            pop.wait_for(state="visible")
            box = pop.bounding_box()
            check("question menu opens as a bottom sheet on a phone", abs((box["y"] + box["height"]) - 844) < 3 and box["width"] >= 385, box)
            p.screenshot(path=os.path.join(SHOTS, "redesign_m_sheet.png"))
            p.click("#tqQuestions .tq-q >> nth=1 >> text=Save to My Questions"); p.wait_for_selector("#tqQuestions")
            check("saved copy is marked 'In My Questions'", p.locator(".badge:has-text('In My Questions')").count() == 1)
        step("question menu + save to My Questions", more_menu)

        def delete_q():
            p.click("#tqQuestions .tq-q >> nth=0 >> summary"); p.click("#tqQuestions .tq-q >> nth=0 >> text=Delete Question")
            amc_confirm(p); p.wait_for_load_state("networkidle")
            check("delete question (confirm dialog) removes it", p.locator("#tqQuestions .tq-q").count() == 1)
        step("delete question", delete_q)

        # add one more so the test is publishable with 2 questions
        def readd():
            p.click("[data-tq-tab=add]")
            blk = p.locator("#blocks .sq-block").nth(0)
            blk.locator(".f-text").fill("Third question")
            for k in "abcd": blk.locator(".f-" + k).fill("t " + k)
            p.click("#saveBtn"); p.wait_for_function("document.querySelectorAll('#tqQuestions .tq-q').length === 2", timeout=10000)
        step("add another question", readd)

        # ───────── My Questions ─────────
        visit("/teacher/bank/questions", "m_my_questions")
        check("My Questions lists the saved question", p.locator(".tq-bq").count() == 1)
        tid2 = create("Algebra Test 2")

        def bank_to_test():
            visit("/teacher/bank/questions")
            p.check(".pickq >> nth=0")
            check("selection bar appears after ticking", p.is_visible("#tqSelBar"))
            p.select_option("#tqSelTest", label="Algebra Test 2 — " + p.eval_on_selector("#tqSelTest option:nth-child(2)", "e => e.textContent.split(' — ')[1]"))
            p.screenshot(path=os.path.join(SHOTS, "redesign_m_my_questions_selected.png"))
            p.click("#tqSelGo"); p.wait_for_url("**/teacher/**")
            check("My Questions -> Add to Test imported into the chosen test", "Second question" in p.content() or "Figure question" in p.content())
        step("add from My Questions", bank_to_test)

        def new_bank_q():
            visit("/teacher/bank/questions/new", "m_bank_form")
            p.fill("#qText", "Bank only question")
            p.click("#openPicker"); p.wait_for_selector(".ip-card")
            p.click(".ip-card >> nth=0")
            for k in "abcd": p.fill("#opt" + k, "b" + k)
            p.click("button:has-text('Save') >> nth=-1"); p.wait_for_url("**/teacher/bank/questions*")
            check("new My Question with library image saved", "Bank only question" in p.content())
        step("new question in My Questions", new_bank_q)

        def import_page():
            visit("/teacher/bank/import/" + tid1, "m_import")
            check("import page shows header + tabs", p.is_visible("#wsHead") and p.is_visible(".tq-tabs"))
            boxes = p.locator(".pickq:not([disabled])")
            if boxes.count():
                boxes.nth(0).check(); p.click("#tqImpGo"); p.wait_for_url("**/teacher/studio/tests/*/questions*")
                check("import page adds the ticked question", p.locator("#tqQuestions .tq-q").count() == 3, p.locator("#tqQuestions .tq-q").count())
            else:
                check("import page has an importable question", False)
        step("import", import_page)

        # ───────── review + publish ─────────
        visit("/teacher/tests/%s/settings" % tid1, "m_rules")
        check("rules page has steps (3 current)", p.locator(".tq-steps li.current").inner_text().strip().endswith("Rules"))
        p.fill("input[name=negative_marks]", "0.25"); p.click("button:has-text('Save rules')"); p.wait_for_url("**/review")
        check("saving rules continues to Review", "Ready to publish" in p.content())
        p.screenshot(path=os.path.join(SHOTS, "redesign_m_review.png"), full_page=True)
        p.click("button:has-text('Publish Test')"); amc_confirm(p); p.wait_for_load_state("networkidle")
        visit("/teacher/tests/%s/review" % tid1)
        check("published test shows Unpublish + View Results on Review", p.is_visible("text=Unpublish to edit") and p.is_visible("a:has-text('View Results') >> nth=-1"))
        visit("/teacher/studio/tests/%s/questions" % tid1, "m_workspace_locked")
        check("published test is locked in the workspace (no add/import tabs)", p.locator("text=Import from My Questions").count() == 0 and p.locator(".tq-q-actions a:has-text('Edit')").count() == 0)

        # ───────── Tests dashboard ─────────
        visit("/teacher/tests", "m_tests")
        check("Tests dashboard shows a published + a draft card", p.locator(".tq-test").count() == 2)
        def filters():
            p.click("[data-tq-filter=published]")
            check("filter 'Published' hides drafts", p.locator(".tq-test:visible").count() == 1)
            p.click("[data-tq-filter=draft]")
            check("filter 'Draft' shows only the draft", p.locator(".tq-test:visible").count() == 1 and "Algebra Test 2" in p.inner_text(".tq-test:visible"))
            p.click("[data-tq-filter=all]"); p.fill("#tqSearch", "zzz")
            check("search with no match shows the empty message", p.is_visible("#tqNoMatch"))
            p.fill("#tqSearch", "")
        step("filters", filters)

        def sheet():
            card = p.locator(".tq-test", has_text="Algebra Test 1")
            card.locator("summary").click()
            pop = card.locator(".tq-pop"); pop.wait_for(state="visible")
            box = pop.bounding_box()
            check("test actions menu is a bottom sheet (not a long popover)", abs((box["y"] + box["height"]) - 844) < 3 and box["height"] <= 844 * 0.8, box)
            p.screenshot(path=os.path.join(SHOTS, "redesign_m_tests_sheet.png"))
            for label in ("Add Questions", "Import Questions", "Preview, Edit", "Unpublish", "Pause", "Notify again", "Delete Test"):
                if card.locator(".tq-pop >> text=" + label).count() == 0:
                    check("menu has " + label, False)
            for label in ("Manage Questions", "Review", "Rules", "View Results"):   # shown as buttons on the card
                if card.locator(".tq-actions >> text=" + label).count() == 0:
                    check("card button " + label, False)
            check("menu + card buttons cover every action", True)
            p.keyboard.press("Escape")
        step("actions sheet", sheet)

        def pause_resume():
            card = p.locator(".tq-test", has_text="Algebra Test 1")
            card.locator("summary").click(); card.locator(".tq-pop >> text=Pause").click(); p.wait_for_load_state("networkidle")
            check("Pause marks the test Paused", p.locator(".tq-test", has_text="Algebra Test 1").locator(".badge:has-text('Paused')").count() == 1)
            card = p.locator(".tq-test", has_text="Algebra Test 1")
            card.locator("summary").click(); card.locator(".tq-pop >> text=Resume").click(); p.wait_for_load_state("networkidle")
            check("Resume marks it Active again", p.locator(".tq-test", has_text="Algebra Test 1").locator(".badge:has-text('Active')").count() == 1)
            card = p.locator(".tq-test", has_text="Algebra Test 1")
            card.locator("summary").click(); card.locator(".tq-pop >> text=Notify again").click(); cf_confirm(p); p.wait_for_load_state("networkidle")
            check("Notify again works (confirm dialog)", "Algebra Test 1" in p.content())
            card = p.locator(".tq-test", has_text="Algebra Test 1")
            card.locator("summary").click(); card.locator(".tq-pop >> text=Unpublish").click(); cf_confirm(p); p.wait_for_load_state("networkidle")
            check("Unpublish lands on the Review page (existing behaviour)", "/review" in p.url)
            visit("/teacher/tests")
            check("Unpublish returns it to Draft", p.locator(".tq-test", has_text="Algebra Test 1").locator(".badge:has-text('Draft')").count() == 1)
        step("pause/resume/notify/unpublish", pause_resume)

        visit("/teacher/tests/%s/results" % tid1, "m_results")
        check("results page loads with empty state", p.is_visible("text=No submissions yet"))

        def archive_restore_delete():
            visit("/teacher/tests")
            card = p.locator(".tq-test", has_text="Algebra Test 2")
            card.locator("summary").click(); card.locator(".tq-pop >> text=Delete Test").click(); cf_confirm(p); p.wait_for_load_state("networkidle")
            check("Delete Test moves it to Deleted tests", p.locator(".ws-deleted:has-text('Algebra Test 2')").count() == 1)
            p.click(".ws-deleted:has-text('Algebra Test 2') >> text=Restore"); p.wait_for_load_state("networkidle")
            check("Restore brings it back", p.locator(".tq-test", has_text="Algebra Test 2").count() == 1)
        step("delete / restore", archive_restore_delete)

        # ───────── Image library ─────────
        visit("/teacher/studio/library", "m_library")
        check("library shows the uploaded image with usage info", p.locator(".tq-img").count() >= 1 and p.locator(".tq-img .badge:has-text('Used in')").count() >= 1)
        def library():
            check("used image cannot be deleted (button disabled)", p.locator(".tq-img:has(.badge:has-text('Used in')) button[type=submit][disabled]").count() >= 1)
            p.click(".tq-img-thumb >> nth=0"); p.wait_for_selector("#tqLightbox[open]")
            check("lightbox shows image metadata", "Category" in p.inner_text("#tqLightbox") and "Usage" in p.inner_text("#tqLightbox"))
            p.screenshot(path=os.path.join(SHOTS, "redesign_m_lightbox.png")); p.click("#lbClose")
            p.fill("#upNew", "Geometry"); p.set_input_files("#tqUpload", [png])
            check("selected file is listed before upload", p.locator("#tqFileList li").count() == 1)
            p.click("#tqUploadGo"); p.wait_for_load_state("networkidle")
            check("upload into a new category works", p.locator(".tq-filter:has-text('Geometry')").count() == 1)
            p.click(".tq-filter:has-text('Geometry')")
            check("category filter shows only that image", p.locator(".tq-img").count() == 1)
            p.click(".tq-img button[type=submit]"); amc_confirm(p); p.wait_for_load_state("networkidle")
            check("unused image can be deleted", p.locator(".tq-img").count() == 0)
        step("library", library)

        visit("/teacher/hybrid/bank", "m_hybrid_bank")
        check("Hybrid Question Bank page still opens", p.locator("text=Hybrid Question Bank").count() >= 1)
        for u in ("/teacher/bank/images", "/teacher/studio/workspace", "/teacher/tests/%s/questions" % tid1, "/teacher/tests/%s/review" % tid1):
            visit(u)
        p.click("#moreBtn"); p.wait_for_timeout(300)
        side = p.inner_text("#sidebar") if p.locator("#sidebar").count() else p.inner_text("aside")
        check("drawer lists every Tests & Questions destination", all(x in side for x in ("Tests", "My Questions", "Image Library", "Hybrid Question Bank", "Hybrid Question Maker")), side[:200])
        p.screenshot(path=os.path.join(SHOTS, "redesign_m_drawer.png"))

        # ───────── desktop ─────────
        desk = b.new_context(viewport={"width": 1280, "height": 860}); d = desk.new_page()
        d.on("pageerror", lambda e: js_errors.append("desktop: " + str(e)[:200]))
        d.goto(BASE + "/teacher/login"); d.fill("input[name=username]", "sir"); d.fill("input[name=password]", "TeacherPass123")
        d.click("button[type=submit]"); d.wait_for_url("**/teacher/dashboard")
        for name, u in (("tests", "/teacher/tests"), ("my_questions", "/teacher/bank/questions"), ("library", "/teacher/studio/library"),
                        ("workspace", "/teacher/studio/tests/%s/questions" % tid1), ("review", "/teacher/tests/%s/review" % tid1),
                        ("rules", "/teacher/tests/%s/settings" % tid1), ("create", "/teacher/tests/create"), ("results", "/teacher/tests/%s/results" % tid1)):
            d.goto(BASE + u); d.wait_for_load_state("networkidle")
            w = d.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
            if w[0] > w[1] + 1:
                overflow.append("desktop %s (%d > %d)" % (u, w[0], w[1]))
            d.screenshot(path=os.path.join(SHOTS, "redesign_d_%s.png" % name), full_page=True)
        d.goto(BASE + "/teacher/tests"); d.locator(".tq-test").first.locator("summary").click()
        box = d.locator(".tq-test").first.locator(".tq-pop").bounding_box()
        check("desktop: actions menu is a compact popover", box["width"] < 320 and box["y"] + box["height"] < 860, box)
        b.close()
finally:
    srv.terminate(); log.close(); shutil.rmtree(tmp, ignore_errors=True)

check("no horizontal overflow on any visited page", not overflow, overflow)
check("no JavaScript errors", not js_errors, js_errors[:5])
failed = [n for n, ok in results if not ok]
print("\nRedesign audit: %d checks, %d passed, %d failed" % (len(results), len(results) - len(failed), len(failed)))
sys.exit(1 if failed else 0)

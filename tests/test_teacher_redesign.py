# -*- coding: utf-8 -*-
"""Teacher UI redesign ("Tests & Questions"): navigation, progress steps, test dashboard, workspace tabs, My Questions
selection, image library and the guarantees that the backend rules did not move.
Run: python -m unittest tests.test_teacher_redesign -v"""
import sys as _sys, os as _os  # noqa: E401
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import re, unittest  # noqa: E402,E401

from appcase import AppCase, CSRF, q_item  # noqa: E402


class Redesign(AppCase):
    def bank_q(self, t, text="Q"):
        return t.post("/teacher/bank/questions/new", data={"question_text": text, "option_a": "1", "option_b": "2", "option_c": "3",
                                                          "option_d": "4", "correct_option": "A", "csrf_token": CSRF})

    # ---------------------------------------------------------------- navigation
    def test_01_sidebar_has_one_tests_and_questions_group_with_every_destination(self):
        html = self.teacher().get("/teacher/dashboard").get_data(as_text=True)
        self.assertIn("Tests &amp; Questions", html)
        for href in ("/teacher/tests", "/teacher/studio/library", "/teacher/hybrid/bank", "/teacher/hybrid/launch"):
            self.assertIn('href="%s"' % href, html, href)
        self.assertNotIn("/teacher/bank/questions", html)                           # My Questions was removed
        group = html.split("Tests &amp; Questions</div>")[1].split("Communication")[0]
        self.assertNotIn("/teacher/studio/workspace", group)                          # the duplicate "Test Workspace" entry is gone

    def test_02_bottom_bar_marks_tests_and_images(self):
        t = self.teacher()
        tests = t.get("/teacher/tests").get_data(as_text=True)
        self.assertRegex(tests, r'<a href="/teacher/tests" class="active"')
        imgs = t.get("/teacher/studio/library").get_data(as_text=True)
        self.assertRegex(imgs, r'<a href="/teacher/studio/library" class="active"')

    def test_03_section_switcher_on_the_list_pages(self):
        t = self.teacher()
        for url, current in (("/teacher/tests", "Tests"), ("/teacher/studio/library", "Image Library")):
            html = t.get(url).get_data(as_text=True)
            self.assertEqual(len(re.findall(r'class="tq-seg"', html)), 1, url)
            self.assertRegex(html, r'class="active" aria-current="page"><i[^>]*></i><span>%s</span>' % re.escape(current), url)

    def test_04_old_workspace_and_library_urls_still_work(self):
        t = self.teacher()
        for url in ("/teacher/studio/workspace", "/teacher/tests", "/teacher/bank/images", "/teacher/bank/", "/teacher/studio/library"):
            self.assertIn(t.get(url).status_code, (200, 302), url)

    def test_05_teacher_assets_reach_teachers_only(self):
        self.assertIn("css/teacher.css", self.teacher().get("/teacher/dashboard").get_data(as_text=True))
        self.assertIn("js/teacher.js", self.teacher().get("/teacher/dashboard").get_data(as_text=True))
        student = self.student().get("/dashboard").get_data(as_text=True)
        self.assertNotIn("teacher.css", student)
        self.assertNotIn("teacher.js", student)

    # ---------------------------------------------------------------- test creation flow
    def test_10_create_page_has_steps_and_keeps_every_field(self):
        html = self.teacher().get("/teacher/tests/create").get_data(as_text=True)
        self.assertIn('class="tq-steps"', html)
        for name in ("title", "subject", "class_name", "duration_minutes", "late_policy", "grace_seconds", "negative_marks", "result_release"):
            self.assertIn('name="%s"' % name, html)
        self.assertIn("Create Draft", html)

    def test_11_steps_follow_the_page_and_link_to_the_real_pages(self):
        t, tid = self.new_test("Steps test")
        self.add_questions(t, tid, [q_item("Q1")])
        html = t.get("/teacher/studio/tests/%d/questions" % tid).get_data(as_text=True)
        cur = re.search(r'<li class="current"[^>]*>(.*?)</li>', html, re.S)
        self.assertIsNotNone(cur)
        self.assertIn("Questions", re.sub(r"<[^>]+>", " ", cur.group(1)))
        steps = html.split('class="tq-steps"')[1].split("</ol>")[0]
        self.assertEqual(len(re.findall(r"<li ", steps)), 3)                              # Details, Questions, Review & Publish
        self.assertIn('href="/teacher/studio/tests/%d/questions#review"' % tid, html)
        # old step pages redirect into the single workspace page
        for old, anchor in (("settings", "#settings"), ("review", "#review")):
            r = t.get("/teacher/tests/%d/%s" % (tid, old))
            self.assertEqual(r.status_code, 302)
            self.assertTrue(r.headers["Location"].endswith("/teacher/studio/tests/%d/questions%s" % (tid, anchor)))

    def test_12_published_test_is_locked_and_has_no_steps_or_edit_entry_points(self):
        t, tid = self.published_test("Locked one", n=1)
        html = t.get("/teacher/studio/tests/%d/questions" % tid).get_data(as_text=True)
        self.assertNotIn('class="tq-steps"', html)
        self.assertNotIn("Import from My Questions", html)
        self.assertNotIn('id="blocks"', html)
        self.assertNotIn("/edit", html.split('id="questions"')[1])
        self.assertIn("This test is published", html)
        # the server rule is unchanged: it still refuses edits
        q = self.q("SELECT id FROM questions WHERE test_id=?", tid)[0]["id"]
        self.assertNotEqual(self.post(t, "/teacher/studio/tests/%d/questions/%d/edit" % (tid, q), {"question_text": "x", "option_a": "1", "option_b": "2", "option_c": "3", "option_d": "4", "correct_option": "A", "marks": "1"}).status_code, 200)

    def test_13_rules_form_is_disabled_for_published_tests_and_server_still_refuses(self):
        t, tid = self.published_test("Rules locked", n=1)
        html = t.get("/teacher/studio/tests/%d/questions" % tid).get_data(as_text=True)
        self.assertNotIn('data-panel="settings"', html)                              # published: the settings section is not offered
        before = self.q("SELECT duration_minutes FROM tests WHERE id=?", tid)[0]["duration_minutes"]
        self.post(t, "/teacher/tests/%d/settings" % tid, {"duration_minutes": "99", "late_policy": "reject", "grace_seconds": "0", "negative_marks": "0", "result_release": "manual"})
        self.assertEqual(self.q("SELECT duration_minutes FROM tests WHERE id=?", tid)[0]["duration_minutes"], before)

    def test_14_review_lists_issues_and_blocks_publish_until_fixed(self):
        t, tid = self.new_test("Empty review")
        url = "/teacher/studio/tests/%d/questions" % tid
        html = t.get(url).get_data(as_text=True)
        self.assertIn("Fix these before publishing", html)
        self.assertRegex(html, r'<button class="btn btn-primary" type="submit" disabled>')
        self.add_questions(t, tid, [q_item("Ready")])
        html = t.get(url).get_data(as_text=True)
        self.assertIn("Ready to publish", html)
        self.assertNotRegex(html, r'type="submit" disabled>\s*<i[^>]*></i> Publish Test')
        self.assertIn("Negative marking", html)

    # ---------------------------------------------------------------- tests dashboard
    def test_20_dashboard_card_shows_all_facts_and_every_action(self):
        t, tid = self.published_test("Dash test", n=2)
        html = t.get("/teacher/tests").get_data(as_text=True)
        card = html.split('data-title="Dash test"')[1].split("</article>")[0]
        for text in ("Published", "Active", "Class", "Questions", "Total marks", "Duration", "Submissions", "Manage Questions", "Review", "Rules",
                     "View Results", "Unpublish", "Pause", "Notify again", "Delete Test", "Add Questions", "Import Questions"):
            self.assertIn(text, card, text)
        self.assertIn('href="/teacher/tests/%d/questions"' % tid, card)

    def test_21_dashboard_tokens_for_filters(self):
        t, tid = self.published_test("Filter pub", n=1)
        t2, tid2 = self.new_test("Filter draft")
        html = t.get("/teacher/tests").get_data(as_text=True)
        self.assertIn('data-status="published"', html)
        self.assertIn('data-status="draft"', html)
        self.assertIn('data-tq-filter="paused"', html)

    def test_22_draft_card_offers_publish_in_menu_and_review_button(self):
        t, tid = self.new_test("Draft actions")
        card = t.get("/teacher/tests").get_data(as_text=True).split('data-title="Draft actions"')[1].split("</article>")[0]
        self.assertIn("/teacher/tests/%d/publish" % tid, card)
        self.assertIn("Review &amp; Publish", card)
        self.assertNotIn("Unpublish", card)
        self.assertNotIn("Notify again", card)

    # ---------------------------------------------------------------- workspace
    def test_30_workspace_tabs_and_panels(self):
        t, tid = self.new_test("Tabs test")
        html = t.get("/teacher/studio/tests/%d/questions" % tid).get_data(as_text=True)
        self.assertIn('data-default="add"', html)                              # empty draft -> Add Questions first
        for hook in ('data-tq-tab="questions"', 'data-tq-tab="add"', 'data-tq-tab="hybrid"', 'data-tq-tab="settings"', 'data-tq-tab="review"',
                     'id="blocks"', 'id="saveBtn"', 'id="addBtn"', 'data-panel="hybrid"', 'data-panel="settings"', 'data-panel="review"'):
            self.assertIn(hook, html, hook)
        self.assertNotIn("Import from My Questions", html)
        self.add_questions(t, tid, [q_item("One")])
        html = t.get("/teacher/studio/tests/%d/questions" % tid).get_data(as_text=True)
        self.assertIn('data-default="questions"', html)
        self.assertIn("Preview (as students see it)", html)

    def test_31_question_card_actions(self):
        t, tid = self.new_test("Card actions")
        self.add_questions(t, tid, [q_item("First"), q_item("Second")])
        html = t.get("/teacher/studio/tests/%d/questions" % tid).get_data(as_text=True)
        self.assertIn("1. First", html)
        self.assertIn("2. Second", html)
        for text in ("Edit", "Move question 1 down", "Add Image", "Set marks", "Delete Question"):
            self.assertIn(text, html, text)
        self.assertNotIn("Save to My Questions", html)
        self.assertEqual(len(re.findall(r'name="dir" value="up"', html)), 2)
        self.assertRegex(html, r'aria-label="Move question 1 up"[^>]*disabled')      # first cannot move up

    def test_32_old_import_page_is_gone_and_hybrid_picker_is_embedded(self):
        t, tid = self.new_test("Import page")
        self.assertEqual(t.get("/teacher/bank/import/%d" % tid).status_code, 404)
        html = t.get("/teacher/studio/tests/%d/questions" % tid).get_data(as_text=True)
        self.assertIn('id="wsHead"', html)
        self.assertIn('data-panel="hybrid"', html)                                  # the picker lives inside the draft workspace
        self.assertEqual(len(self.q("SELECT id FROM questions WHERE test_id=?", tid)), 0)

    # ---------------------------------------------------------------- My Questions


    def test_41_published_tests_are_not_offered_as_import_targets(self):
        t, tid = self.published_test("Pub target", n=1)
        self.bank_q(t, "Any")
        self.assertNotIn('<option value="%d">Pub target' % tid, t.get("/teacher/bank/questions").get_data(as_text=True))





    # ---------------------------------------------------------------- image library
    def test_50_library_has_upload_filters_lightbox_and_category_form(self):
        html = self.teacher().get("/teacher/studio/library").get_data(as_text=True)
        for hook in ('id="tqUpload"', 'name="new_category"', 'id="tqLightbox"', "/teacher/studio/library/category", "Images by Category"):
            self.assertIn(hook, html, hook)

    # ---------------------------------------------------------------- results + safety
    def test_60_results_page_empty_state(self):
        t, tid = self.published_test("Res test", n=1)
        html = t.get("/teacher/tests/%d/results" % tid).get_data(as_text=True)
        self.assertIn("No submissions yet", html)

    def test_61_no_inline_handlers_or_banned_names_on_redesigned_pages(self):
        t, tid = self.new_test("Banned names")
        self.add_questions(t, tid, [q_item("One")])
        self.bank_q(t, "Bank")
        for url in ("/teacher/tests", "/teacher/studio/tests/%d/questions" % tid, "/teacher/tests/%d/review" % tid, "/teacher/tests/%d/settings" % tid,
                    "/teacher/bank/questions", "/teacher/bank/questions/new", "/teacher/bank/import/%d" % tid, "/teacher/studio/library",
                    "/teacher/tests/create", "/teacher/tests/%d/results" % tid):
            html = t.get(url).get_data(as_text=True)
            self.assertNotRegex(html, r"\son(click|change|submit|input)=", url)
            cleaned = html.replace("Hybrid Question Bank", "")
            for old in ("Question Bank", "Question Studio", "Test questions", "Saved questions"):
                self.assertNotIn(old, cleaned, "%s %s" % (url, old))

    def test_62_helper_lists_only_editable_tests(self):
        from backend.routes.teacher import ui_helpers
        t, tid = self.new_test("Helper draft")
        pt, pid = self.published_test("Helper pub", n=1)
        with self.app.app_context():
            ids = [x["id"] for x in ui_helpers.draft_tests()]
            limits = ui_helpers.image_limits()
        self.assertIn(tid, ids)
        self.assertNotIn(pid, ids)
        self.assertGreaterEqual(limits["files"], 1)


if __name__ == "__main__":
    unittest.main()

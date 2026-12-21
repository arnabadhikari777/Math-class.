# Teacher-First Redesign - File Change Report

Baseline before any edit: 648 passed, 1 failed (`test_old_unused_add_questions_template_is_gone`, which expected the legacy template to be deleted), 8 skipped.
Final: **654 passed, 0 failed, 8 skipped** (skips = tests that need `npm install jsdom`; they were skipped before as well).

## New teacher workflow (two working pages)
1. **Create Test** (`/teacher/tests/create`) -> draft created -> redirect to
2. **Question Workspace** (`/teacher/studio/tests/<id>/questions`), one page with sections (tabs, `#hash` addressable):
   Questions (list, preview, edit, reorder, delete, per-question marks, "same marks for all") | Add manually | Hybrid questions
   (category/class/subject/chapter/test-name/difficulty/date filters, search, preview cards, multi-select, import into THIS draft, duplicate prevention) |
   Settings | Review & Publish (validation warnings, summary, Publish / Unpublish, notification on publish only).

## A. Modified files
- `backend/routes/teacher/tests.py` - create -> workspace; `test_settings` POST saves and returns to `#review` (GET redirects to `#settings`); `test_review` GET redirects to `#review`; publish/unpublish/delete-question redirects go to the workspace. Archive/restore/delete/toggle/unpublish/notify untouched.
- `backend/routes/teacher/question_studio.py` - workspace view now also supplies validation issues + Hybrid picker context; removed `question_save_to_library`; added `question_marks` and `marks_all` (draft only).
- `backend/routes/teacher/hybrid.py` - new `picker_context()`; `/bank` uses the shared partial. SSO, launch-token, import route and Hybrid API untouched.
- `backend/routes/teacher/question_bank.py` - removed My Questions list/create/edit/delete and `import_to_test` + exclusive helpers; kept image-library redirects/actions, `cdn_thumb` filter, `qimg()`.
- `backend/routes/web/student.py` - added `/ai/fullscreen` only.
- `templates/teacher/studio/studio_questions.html`, `templates/teacher/create_test.html`, `templates/teacher/teacher_dashboard.html` (Create New Test, Continue/Open buttons, My Questions link removed), `templates/teacher/hybrid/bank.html` (now just header + shared partial), `templates/teacher/studio/workspace_home.html` (**only** the "Import Questions" menu link target, which pointed at the removed page; label and look unchanged), `templates/partials/_ws_tabs.html`, `_test_steps.html` (3 steps), `_workspace_head.html`, `_studio_nav.html` (My Questions tab removed), `templates/base.html` (nav + asset versions).
- `static/js/teacher.js` (tab hash routing, `tq:panel` event, active tab scrolled into view), `static/js/hybrid_bank.js` + `hybrid_generated.js` (one `hybrid:imported` event after a successful import), `static/js/ai-widget.js`, `static/css/teacher.css`, `static/css/ai-widget.css`, `static/css/ds.css` (student polish, scoped to `body.student-shell:not(.exam-page)`).
- Tests updated to the new workflow: `test_hybrid.py` (+6 new), `test_teacher_redesign.py`, `test_workspace_v3.py`, `test_question_bank.py`, `test_publish.py`, `test_ui_v2.py`, `test_mobile_layout_stage6.py`.

## B. New files
- `templates/teacher/partials/hybrid_question_picker.html` - the picker UI moved out of `bank.html`; used by the workspace (fixed to the current draft, scripts lazy-loaded on first open) and by `/teacher/hybrid/bank` (draft chooser).
- `templates/teacher/partials/test_settings_panel.html`, `test_review_panel.html` - the former standalone Settings / Review pages, now embedded sections.
- `templates/student/ai_fullscreen.html`, `tests/test_ai_fullscreen.py`, this report.

## C. Deleted files (all verified unreferenced after the change)
`templates/teacher/bank/bank_import.html`, `bank_questions.html`, `bank_question_form.html` (only served the removed My Questions routes), `bank_images.html` (dead: `/teacher/bank/images` already redirected to the Image Library, which has its own template), `templates/teacher/add_questions.html` (route already redirected), `templates/teacher/test_review.html`, `test_settings.html` (content moved into the partials above; their URLs still work as redirects).

## D. Preserved
All Tests page (`workspace_home.html`, `manage_tests.html`, `/teacher/tests`, `render_workspace`), `services/question_library.py`, `publish_service.py`, `notification_service.py`, `image_service.py`, `image_store.py`, `db/connection.py`, `db/migrations.py`, `routes/teacher/results.py`, `students.py`, `communication.py`, `notes.py`, `media.py`, `cleanup.py`, `routes/api/ai_api.py`, exam/timer/autosave/submit/result/leaderboard code, Hybrid backend and SSO.
Note: the "My Questions" segment disappeared from the shared navigation strip that is also shown above the All Tests list, because its target route no longer exists.

## E. Backend changes
- Removed routes: `/teacher/bank/questions[...]`, `/teacher/bank/import/<id>`, `/teacher/studio/questions/<id>/save-to-library` (404 now).
- New routes: `POST /teacher/studio/tests/<id>/questions/<q>/marks`, `POST /teacher/studio/tests/<id>/marks`, `GET /ai/fullscreen`.
- Redirects kept: `/teacher/tests/<id>/review|settings|questions`, `/teacher/bank/`, `/teacher/bank/images`.
- Duplicate-import protection, draft-only editing, class/CSRF checks: unchanged (shared service + DB unique index).

## F. Database
No migration, no schema change, no data deleted. `bank_questions`, `bank_images`, `bank_categories` stay (Hybrid import uses `bank_questions` as staging).

## G. Environment
No `.env` change.

## H. Testing (actually run)
- `python -m pytest tests` -> 654 passed, 8 skipped (jsdom missing).
- Real Chromium (Playwright, 390x844): create test -> lands in workspace; manual question saved via the real form; tabs switch and the URL hash follows; Hybrid scripts load exactly once (the Hybrid API is unreachable from the sandbox, so the picker showed its "Failed to fetch" error state - real Hybrid data was **not** exercised end to end); per-question marks; settings saved -> back to Review; Publish -> status `published`, add/hybrid/settings sections disappear; All Tests page renders; no JS errors.
- Student AI: Full screen button -> `/ai/fullscreen?c=<id>`; same conversation and messages shown, no new conversation row created, exit returns to the previous page; panel fills 390x844.
- Not done / not verified: Hybrid import with live Hybrid data; per-page redesign of every student template (only the scoped CSS polish in `ds.css` was applied - the student templates themselves were not rewritten and the result was not reviewed page by page); desktop-width visual review.

## I. Deployment (PythonAnywhere)
1. Backup: `cp database.db database.db.bak-$(date +%F)`.
2. Upload/extract the ZIP over the project folder (keep your `.env`, `database.db`, uploads).
3. Bash console: `workon <venv>; pip install -r requirements.txt` (no new packages).
4. Web tab -> **Reload**.
5. Hard-refresh the browser once (CSS/JS versions were bumped).
Rollback: restore the previous project folder + reload; the database was not changed.

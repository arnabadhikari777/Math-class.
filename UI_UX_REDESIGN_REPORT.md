# UI/UX Redesign Report — Teacher "Tests & Questions"

Scope: Teacher-side Question Management and Test Management. Backend, database schema, business rules,
authentication, notifications and the Hybrid Question Maker were **not** changed.

## 1. What changed

### Navigation (one unified area)
| Before | After |
|---|---|
| Sidebar: *Tests*, *Test Workspace* (same page twice), *My Questions*, *Image Library* | One sidebar group **Tests & Questions**: Tests, My Questions, Image Library, Hybrid Question Bank, Hybrid Question Maker |
| Sub-tabs repeated inside each page | One 3-part switcher (**Tests / My Questions / Image Library**) on the three list pages |
| Per-test pages had a second header + tab bar | Breadcrumb → selected-test card → progress steps → workspace tabs |
| Bottom bar: Tests / My Questions | Bottom bar: **Tests** / **Questions** (Questions also covers Image Library) |

### Test creation flow
`Details → Questions → Rules → Review` progress bar (draft tests only; published tests are locked, so no to-do list is shown).
Workspace tabs: **Questions | Add Questions | Import from My Questions**. An empty draft opens on *Add Questions*.
Question cards: Edit, move up/down, and a "⋯" menu (image, save to My Questions, delete). *Preview (as students see it)* toggles a student view.
Review page: summary, problem list, student-view question list, sticky Publish / Unpublish bar.

### Tests dashboard
Cards show title, class, Draft/Published, Active/Paused, questions, total marks, duration, submissions.
Search + filters (All / Draft / Published / Paused). Four main actions are buttons on the card; the rest are in a short "More" menu
(bottom sheet on phones, popover on desktop).

### My Questions / Image Library
My Questions: search, category filter, "with image", card list, tick-and-add-to-draft-test bar (posts to the **existing** import route), edit, delete (confirm).
Question form now uses the shared image picker (select **or upload**).
Image Library: drag-and-drop upload with file list and client-side size/count check, category chips, new-category form, file-name search,
preview dialog with metadata and usage, delete still disabled for images in use.

### Mobile / visual
`static/css/teacher.css` (teacher sessions only, `tq-` prefix): 44 px touch targets, no horizontal overflow, bottom-sheet menus and confirmations,
results table becomes cards on phones, sticky save/publish bars above the bottom bar, empty states, light/dark through existing tokens.

## 2. Files

New: `static/css/teacher.css`, `static/js/teacher.js`, `templates/partials/_test_steps.html`, `_ws_tabs.html`,
`backend/routes/teacher/ui_helpers.py`, `tests/test_teacher_redesign.py`, `tests/browser/teacher_redesign_audit.py`.

Rewritten templates: `base.html` (sidebar, bottom bar, teacher assets), `partials/_studio_nav.html`, `_workspace_head.html`,
`studio/workspace_home.html`, `studio/studio_questions.html`, `studio/studio_question_edit.html`, `studio/studio_library.html`,
`bank/bank_questions.html`, `bank/bank_question_form.html`, `bank/bank_import.html`, `create_test.html`, `test_settings.html`,
`test_review.html`, `test_results_view.html`, `confirm_delete.html` (minor), `teacher_dashboard.html` (quick actions).

Backend (additive, read-only): `ui_helpers.py` (`draft_tests()`, `image_limits()`) registered as Jinja globals with 3 lines in `bootstrap.py`.
No route, service, schema or Hybrid file was touched (verified by diff against the uploaded ZIP).

Removed: `templates/teacher/add_questions.html` — an unreferenced dead template that an existing test (`test_old_unused_add_questions_template_is_gone`) already required to be gone.

## 3. Feature preservation checklist

| Existing feature | Where it is now |
|---|---|
| Create test (all 8 fields) | Tests → *Create a New Test* (rules in a collapsible section) |
| Manage Questions | Test card button / Workspace |
| Add questions manually (text and/or image, 4 options, marks) | Workspace → *Add Questions* tab |
| Import from My Questions | Workspace tab *Import from My Questions*; card menu *Import Questions*; My Questions → tick → *Add to Test* |
| Saved questions never auto-added | Unchanged (import is explicit) |
| Edit question | Question card → *Edit* |
| Delete question (confirm) | Question card → ⋯ → *Delete Question* |
| Reorder | Question card ↑ / ↓ |
| Add / change / remove question image | Question card → ⋯ |
| Save test question to My Questions | Question card → ⋯ (also on published tests) |
| Preview test | *Preview (as students see it)* toggle; Review page list |
| Rules & duration | Test card *Rules*; step 3 |
| Review before publishing, problem list | Test card *Review & Publish*; step 4 |
| Publish (confirm) | Review page; card ⋯ → *Publish* |
| Unpublish (confirm) | Review page; card ⋯ → *Unpublish* |
| Pause / Resume | Card ⋯ |
| Notify again (confirm) | Card ⋯ |
| View results, answers, PDF, print, release/hide results | Card *View Results* → unchanged page, restyled |
| Delete test → Deleted tests, Restore, Delete forever | Card ⋯ → *Delete Test*; "Deleted tests" list |
| Data Cleanup | Sidebar *Advanced*; link at bottom of Tests |
| My Questions: browse, search, category/with-image filter, new, edit, delete, save & add another | My Questions |
| Image Library: upload, categories, filter, preview, metadata, usage, delete restriction, delete empty category | Image Library |
| Pick existing image while creating/editing questions | Shared picker (workspace, edit page, **and** My Questions form) |
| Hybrid Question Maker / Hybrid Question Bank | Sidebar group, dashboard quick actions (unchanged pages) |
| Published test locks question editing | Unchanged (server rule); UI hides edit entry points |
| Old URLs (`/teacher/tests`, `/teacher/studio/...`, `/teacher/bank/...`) | All unchanged |

## 4. Verification actually performed

* `pytest tests --ignore=tests/browser`: **396 passed** (baseline 371 passed + 1 failing; 24 new tests).
* `tests/browser/teacher_redesign_audit.py` (Chromium, 390 px touch phone + 1280 px desktop, fake Cloudinary): **52/52 checks**,
  no horizontal overflow and no JavaScript errors on any visited page. Covers create, add with image upload, preview, reorder, edit,
  save to My Questions, delete, My Questions → test, new My Question, import, rules, review, publish, filters, menus, pause/resume,
  notify, unpublish, results page, archive/restore, library upload/lightbox/delete restriction, Hybrid Question Bank page, drawer links.
* `tests/browser/mobile_audit.py` (11 widths 320–1920 px, student + teacher, light + dark): **0 page/viewport combinations with layout issues**.
* Existing tests changed on purpose (labels only): `test_ui_v2.py` ×2, `test_workspace_v3.py` ×1 — the duplicate "Test Workspace" menu entry no longer exists.

## 5. Known remaining issues / not verified

* Real Cloudinary, real push notifications and the PythonAnywhere deployment were not exercised (faked / offline).
* Results page with real student rows was verified only by the existing unit tests, not visually.
* Icons come from the Font Awesome CDN, unavailable in the test sandbox, so screenshots had no icons.
* `tests/browser/run_browser_tests.py` (older smoke script) stops at its student-login step in this sandbox; its teacher part was updated for the new UI but not completed end-to-end. The new audit replaces it for the teacher side.
* Unreferenced legacy leftovers were **kept**: `templates/teacher/manage_tests.html`, `bank/bank_images.html`, and the old `.act-menu` / `.subnav` / `.ws-*` rules in `app.css`.
* The unpublish route still redirects to the Review page (existing behaviour, deliberately unchanged).

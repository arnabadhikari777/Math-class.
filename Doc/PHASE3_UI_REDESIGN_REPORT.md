# Phase 3 - Website-wide UI/UX redesign: report

Scope: frontend only (Jinja templates, CSS, two small icon assets, browser test tools).
`backend/`, `app.py`, `database` schema/data, `chat-status-engine/`, `hybrid-question-maker/` are byte-for-byte unchanged
(verified with `diff -r` against the uploaded ZIP).

## 1. What was found first

* `static/css/ds.css` (a "Design System" file) existed in the ZIP but was **not linked from any template**, was unfinished (no chat,
  feedback or motion sections) and its dark-mode wordmark gradient differed from the original. It is now the single global design layer,
  linked last in `base.html` (`?v=9`), completed and corrected.
* The public header clipped the brand wordmark on phones (`max-width` + ellipsis: 74px at 320px, 105px at 390px).
* The chat unread badge was styled only in `chat.css` (loaded on /chat), so on every other student page the number fell out of the
  nav as plain text. Fixed in `ds.css`.
* The ZIP referenced PWA icons that did not exist (maskable 192/512, icon-180/96/48). They were generated from the original `icon-512.png`.
* Five tests were already failing before any change (4 PWA/icon, 1 leftover template, 1 duplicated Contact link in the public menu). All pass now.

## 2. Brand wordmark ("Unpredictable Class")

Its CSS rules were not touched. Measured in a real browser, original vs. new, light + dark, widths 320/360/390/430/641/768/820/1024/1366/1920:
**0 differences** in font family, weight, size, letter-spacing, case, colour, gradient and line-height.
The only change is that it is no longer clipped or squeezed: it keeps its natural width (128px at phone sizes) at every viewport.

## 3. Design system (global, in `static/css/ds.css`)

* Palette: deep blue primary, indigo secondary, violet accent, soft neutral surfaces; deep navy dark theme. All via CSS variables, both themes.
* Type: existing Inter + Noto Sans Bengali; tabular numerals for statistics; `text-wrap: balance` on headings; long names wrap (`overflow-wrap: anywhere`).
* Components: one button/badge/form/card/table language; calm solid chat bubbles; consistent exam options (same hollow radio in light and dark);
  focus-visible rings; skeleton shimmer utility; `prefers-reduced-motion` respected; tap targets >= 40px.
* Layout rules: no horizontal overflow, wide tables scroll inside `.table-wrap`, bottom navigation on phones.

## 4. Pages that received new layouts in this phase

* Public homepage (hero with decorative graph, stats strip, notices list, bento features, app band, contact strip), public header (Teacher Login always visible).
* Student dashboard: identity header (large round avatar from the uploaded picture, name as the H1, class/roll chips), KPI strip, quick actions.
* Student profile header (same identity treatment).
* Teacher dashboard: grouped quick actions, doubts banner moved below the KPIs (overview -> attention -> tests/results -> actions).
* Teacher student list: avatars, readable mobile cards, search/filter grid.
* Leaderboard, announcements, audit log, data cleanup, student history, teacher activity: tables made scroll-safe on phones.

All other templates (auth, notes, doubts, settings, chat, test info/confirm/exam/result, teacher test workspace/questions/bank/library/review/settings/results,
Hybrid Question Bank, admit student, upload note, error pages) already shared the design system and were checked in screenshots and by the audit
below; they were polished through the shared CSS, not rebuilt.

## 5. Modified files

Modified: `static/css/ds.css`, `templates/base.html`, `templates/public/index.html`, `templates/student/student_dashboard.html`,
`templates/student/leaderboard.html`, `templates/teacher/teacher_dashboard.html`, `templates/teacher/students_list.html`,
`templates/teacher/announcements.html`, `templates/teacher/audit_log.html`, `templates/teacher/data_cleanup.html`,
`templates/teacher/student_history.html`, `templates/teacher/teacher_activity.html`.
Added: `static/icons/icon-180.png`, `icon-96.png`, `icon-48.png`, `icon-192-maskable.png`, `icon-512-maskable.png`,
`tests/browser/design_shots.py`, `tests/browser/design_audit.py`, `Doc/phase3_screenshots/`.
Removed: `templates/teacher/add_questions.html` (unused; an existing test required it to be gone).

## 6. Verification actually performed

* `pytest tests`: **648 passed, 7 skipped, 0 failed** (baseline before changes: 5 failed).
* Real-browser audit (`tests/browser/design_audit.py`, Chromium, local Font Awesome + Inter + Noto Sans Bengali): 72 pages/states x 9 widths
  (320, 360, 375, 390, 430, 768, 1024, 1366, 1920) in light, plus 320/390/768/1366 in dark = **572 combinations, 0 issues**
  (horizontal overflow, header reachability, tap targets, input font size, floating-element overlap, JS errors, HTTP errors).
* Screenshots before/after in `Doc/phase3_screenshots/` (mobile 390px and desktop 1366px, light and dark, for the key pages).
* Seeded data in the audit: a student with a 38-character Bengali name and picture, real attempts/results, a real chat conversation with replies and seen ticks.

## 7. Not verified / remaining

* No real devices, Safari/iOS or Firefox: only Chromium.
* Hybrid Question Maker's own interface runs on its separate service; only the Hybrid Question Bank page inside this app was captured, in its
  "not connected" state. Its generation/loading UI was not visually tested.
* Push notifications, Cloudinary uploads and the Chat Status Engine service were not run (no keys/network); only the unchanged integration code paths covered by existing tests.
* The homepage has no `<footer>` element: an existing browser audit rule enforces its earlier removal, so "contact" is a closing section instead.
* The floating AI chat button is also visible during exams (existing behaviour, left as is - it is a product decision).
* Dead rules from the old look remain in `app.css` (harmless, overridden); `contact.html` keeps its own inline styling.
* On 320-360px phones the teacher header hides the small round logo icon (the wordmark itself is unchanged) so five controls fit.

# Live Classroom: Testing Report ও Changed Files

## ফলাফল (পুরো test suite)
`python -m pytest tests -q` → **736 passed, 1 failed, 10 skipped**
- Failed: `test_old_unused_add_questions_template_is_gone`। আমার পরিবর্তনের **আগেও** fail করত (`templates/teacher/add_questions.html` project-এ রয়ে গেছে)। ফাইলটা ছোঁয়া হয়নি।
- Skipped: node/jsdom/katex না থাকায় ৯টি JS test, ১টি fixture test। নতুন `static/js/live.js`-এর আলাদা automated test নেই।

## Brief-এর ১২টি test (`tests/test_live_classes.py`, Google-এর জায়গায় fake)
| # | বিষয় | অবস্থা |
|---|---|---|
| 1-2 | Connect ও callback (state, PKCE, scope) | Fake দিয়ে pass |
| 3 | Token refresh, revoked token | Fake দিয়ে pass |
| 4-5 | Meet creation, storage, duplicate, failure | Fake দিয়ে pass |
| 6-8 | Student list, join window, অন্য class/unverified আটকানো | Pass |
| 9-11 | Reschedule, cancel, ৬০ মিনিটে completion, early end | Pass |
| 12 | Mobile | 360px-এ browser screenshot (test mode): horizontal overflow নেই। আসল phone-এ দেখা হয়নি |

## যাচাই করা হয়নি
- আসল Google account দিয়ে OAuth বা Meet তৈরি (credentials নেই)।
- Free account-এ knock/admit আচরণ, PythonAnywhere-এ deploy।
`GOOGLE_MEET_SETUP.md`-এর ৫ নম্বর ধাপ অনুযায়ী যাচাই করতে হবে।

## Database
Migration `026_live_classes`: শুধু নতুন table `google_oauth`, `live_classes`। পুরোনো table বদলায়নি।

## নতুন ফাইল
- backend/db/m026_live_classes.py
- backend/services/google_meet.py, live_class_service.py
- backend/routes/teacher/live_classes.py, backend/routes/web/live_classes.py
- templates/teacher/live_classes.html, live_class_detail.html
- templates/student/live_classes.html, templates/partials/_live_form.html
- static/css/live.css, static/js/live.js
- tests/test_live_classes.py
- GOOGLE_MEET_SETUP.md, LIVE_CLASS_TEST_REPORT.md

## বদলানো ফাইল
- backend/bootstrap.py, config.py, db/migrations.py
- backend/middleware/security.py (CSP `form-action`-এ accounts.google.com)
- backend/routes/web/student.py (dashboard card)
- templates/base.html (menu link), teacher_dashboard.html, student_dashboard.html
- requirements.txt (cryptography), .env.example
- tests/test_backend.py (migration list)

Chat, Chat Status Engine, Hybrid Question Maker ও AI-এর code বদলায়নি।

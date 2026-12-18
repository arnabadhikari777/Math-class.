# PHASE 1 — Test Report

পরিবেশ: Python 3.12.3, Node v22.23.5। নেটওয়ার্ক বন্ধ, তাই `pytest`, `pywebpush`, `py_vapid`, `jsdom`, `playwright` ইনস্টল করা যায়নি। টেস্ট চালানো হয়েছে `python -m unittest discover -s tests -p "test_*.py"` দিয়ে (প্রজেক্টের টেস্ট `unittest`-ভিত্তিক)। কোনো টেস্ট skip বা সরিয়ে "পাস" দেখানো হয়নি।

## সারসংক্ষেপ

| | আগে (মূল ZIP) | পরে |
|---|---|---|
| মোট Python টেস্ট | 617 | 632 (+১৫ নতুন) |
| ব্যর্থ (failures) | 1 | 1 (একই) |
| Error | 1 | 1 (একই) |
| Skipped | 6 | 6 (একই) |
| নতুন ১৫টি টেস্ট | — | সব পাস |

পরিবর্তনের ফলে নতুন কোনো ব্যর্থতা আসেনি।

## ব্যর্থ টেস্ট ও কারণ (দুটোই পরিবর্তনের আগেও একইভাবে ব্যর্থ ছিল)

1. `test_exam_stage56 … test_old_unused_add_questions_template_is_gone` — FAIL। টেস্ট ধরে নেয় `templates/teacher/add_questions.html` মুছে ফেলা হয়েছে, কিন্তু ফাইলটা ZIP-এ আছে। কোনো feature বাদ না দেওয়ার নিয়মে আমি ফাইলটা মুছিনি বা টেস্ট বদলাইনি। আপনি ঠিক করুন ফাইলটা সত্যিই বাদ যাবে কি না।
2. `test_pwa_push_rebrand … test_vapid_problems_flags_missing_and_mismatched_keys_but_accepts_a_real_pair` — ERROR (`ModuleNotFoundError: py_vapid`)। এই পরিবেশে `pywebpush` / `py_vapid` নেই; এটা পরিবেশের সীমাবদ্ধতা, কোডের ত্রুটি নয়। `pip install -r requirements.txt` করা পরিবেশে চালিয়ে দেখতে হবে।

## Skipped (৬টি, আগেও একই)
- ৫টি DOM টেস্ট (`ai-widget`, `chat` screen, `chat engine client`, `math editor`, `push UI`): `jsdom` নেই। **এগুলো চালানো যায়নি, তাই ফলাফল অজানা।**
- ১টি: `ENGINE_FIXTURE_OUT` সেট না থাকায় token fixture লেখা হয় না।

## JavaScript টেস্ট

| ফাইল | আগে | পরে |
|---|---|---|
| `tests/js/mathlib.test.js` | পাস (7) | পাস |
| `tests/js/sw_behaviour.test.js` | পাস (9) | পাস (৯) — fallback title ও cache নাম নতুন নামে আপডেট করে |
| `tests/hqg_grouping_test.js` | পাস | পাস |
| `ai-widget.dom`, `chat.dom`, `chat_engine.dom`, `mathpad.dom`, `push_ui.dom`, `shell_logic` | চলেনি (`Cannot find module 'jsdom'`) | চলেনি (একই কারণ) |

সব `static/js/*.js` ও `static/sw.js`-এ `node --check` (syntax) পাস। `python -m compileall` পাস। `manifest.json` বৈধ JSON।

## বিভাগ অনুযায়ী

| বিভাগ | টেস্ট | ফল |
|---|---|---|
| Branding | `test_phase1_rebrand.Branding` (৭) + `test_pwa_push_rebrand.Rebrand` | পাস — সাইটের ফাইলে পুরোনো নাম নেই; ৭টি পাবলিক পেজ + teacher dashboard/students রেন্ডার করা HTML-এ পুরোনো নাম নেই; integration identifier অক্ষত |
| PWA | `test_pwa_push_rebrand` (২৩), `sw_behaviour.test.js` | ২২ পাস, ১ error (`py_vapid` নেই, ওপরে) , ১ skip (jsdom) |
| Names/AI | `NamesStayAsGiven` (৩), `test_ai*`, `test_upgrade_push_names` | পাস |
| Student Management UI | `StudentManagementUi` (২) | পাস (`%` সার্চ আগে সবাইকে দেখাত, এখন শুধু মিলেটাকে) |
| Push TTL | `AnnouncementPushTtl` (৩) + `test_upgrade_push_names` | পাস — default ৩ দিন, `.env` মান কাজ করে, ভুল মানে ৩ দিনে ফেরে |
| Chat regression | `test_chat`, `test_chat_stage5`, `test_chat_status_engine` | পাস (কিছু skip: jsdom/fixture) |
| HQM regression | `test_hybrid` (১৭), `hqg_grouping_test.js` | পুরো suite-এ পাস। **নোট:** `tests/` ফোল্ডারের ভেতর থেকে আলাদা চালালে `test_06b` ব্যর্থ হয় (সম্পর্কিত পথ `static/js/…` প্রজেক্ট রুটে খোঁজে) — মূল ZIP-এও একই, পরিবর্তনের ফল নয়। প্রজেক্ট রুট থেকে চালাতে হবে |
| IST | `test_ist_timezone` (১৩) | পাস |
| DB migration | `test_migrations_upgrade`, `test_backend` | পাস; `backend/db/` ফোল্ডার মূল ZIP-এর সাথে হুবহু এক |

## যা যাচাই করা যায়নি (মিথ্যা পাস দেখানো হয়নি)
- আসল ফোনে PWA ইনস্টল/নাম পরিবর্তন, আসল push delivery।
- ব্রাউজারে চোখে দেখা (header wordmark, Student Management মোবাইল লেআউট) — `playwright` নেই; শুধু রেন্ডার করা HTML-এর টেক্সট ও কাঠামো পরীক্ষা হয়েছে।
- jsdom-ভিত্তিক ছয়টি JS টেস্ট (ওপরে)।
- `pywebpush` ছাড়া push পাঠানোর আসল পথ।
- `chat-status-engine` (Go/Rust) ও HQM-এর নিজস্ব টেস্ট — Phase 1-এ ছোঁয়া হয়নি।
- আসল ইমেইল পাঠানো (SMTP কনফিগ নেই)।

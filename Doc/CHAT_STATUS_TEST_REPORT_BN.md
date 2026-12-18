# CHAT STATUS — Phase 2 Test Report

পরিবেশ: Python 3.12.3, Node v22.23.5, `curl`, `bash`, PyYAML। **Go, Rust (cargo), MongoDB, jsdom, pytest, pywebpush/py_vapid নেই; নেটওয়ার্ক বন্ধ।** টেস্ট চালানো হয়েছে `python -m unittest discover -s tests -p "test_*.py"` (প্রজেক্ট রুট থেকে) এবং `node tests/js/<file>` দিয়ে। কোনো টেস্ট সরিয়ে বা দুর্বল করে "পাস" দেখানো হয়নি।

## সারসংক্ষেপ

| | Phase 2 শুরুর আগে (Phase 1 ZIP) | এখন |
|---|---|---|
| Python টেস্ট | 632 | 648 (+১৬ নতুন, সব পাস) |
| Failure | 1 | 1 (একই) |
| Error | 1 | 1 (একই) |
| Skipped | 6 | 6 (একই) |
| নতুন JS টেস্ট | — | `engine_timeout.test.js` ৬/৬ পাস |

নতুন কোনো ব্যর্থতা আসেনি। দুটি ব্যর্থতাই আগের Phase-গুলো থেকে আছে:
1. `test_exam_stage56 … test_old_unused_add_questions_template_is_gone` — FAIL: `templates/teacher/add_questions.html` ফাইলটা আছে, টেস্ট চায় নেই। Feature বাদ না দেওয়ার নিয়মে ছুঁইনি।
2. `test_pwa_push_rebrand … test_vapid_problems_…` — ERROR: `py_vapid` মডিউল নেই (পরিবেশের সীমা)।

## তোমার চাওয়া তালিকা অনুযায়ী অবস্থা

| পরীক্ষা | অবস্থা | কীভাবে |
|---|---|---|
| Go Unit Tests | **চালানো যায়নি (Untested)** | Go নেই। আগের রিপোর্ট বলে আসল MongoDB-তে পাস; আমি পুনরায় চালাইনি |
| Rust Unit Tests | **চালানো যায়নি (Untested)** | cargo নেই; একই কথা |
| MongoDB Integration Tests | **চালানো যায়নি (Untested)** | MongoDB নেই |
| Python Backend Tests | পাস (১ পুরোনো fail, ১ পুরোনো error বাদে) | 648 টেস্ট |
| JavaScript Chat Tests | আংশিক | `engine_timeout.test.js` (৬) ও `sw_behaviour` (৯) পাস; `chat.dom`, `chat_engine.dom`, `ai-widget.dom`, `mathpad.dom`, `push_ui.dom`, `shell_logic` — jsdom নেই, **চলেনি, ফল অজানা** |
| JWT Authentication | আংশিক | Python-সাইড টোকেন (HS256, iss/aud/exp/typ, event token-এর বাঁধা claim, read-only) — `test_chat_status_engine` ও নতুন টেস্ট পাস। Go/Rust-এর যাচাই: শুধু কোড পড়ে claim নাম ও নিয়ম মেলানো (নতুন contract টেস্ট) — **চালানো নয়** |
| Two-user Chat E2E | পাস (Python, SQLite, আসল Chat API) | দুই ছাত্র; Engine OFF ও ON; sent → delivered → seen → reload |
| Online/Offline | **Untested** (এখানে) | Go presence চালানো যায়নি; Python/JS-এর ফলব্যাক পাস |
| Last Seen Privacy | আংশিক | Python token-এ `pls`/`peers` (পাস); Go-র প্রয়োগ চালানো যায়নি |
| Sent/Delivered/Seen | আংশিক | SQLite স্থিতি ও "seen থেকে পেছনে যায় না" — পাস (Python)। Rust receipts (MongoDB) চালানো যায়নি |
| Multiple Device | **Untested** | Go + MongoDB লাগে |
| Engine OFF Fallback | পাস | `CHAT_STATUS_ENABLED=0`: পুরোনো Chat, `{"enabled": false}`, মেসেজে `engine` নেই। ভুল কনফিগ = শুধু Engine বন্ধ (subprocess টেস্ট) |
| Vercel API Health | **Untested** | আসল Vercel নেই। health কোড কেবল পড়া হয়েছে |
| GitHub Actions Worker | আংশিক পাস | workflow-এর শেল-স্ক্রিপ্ট স্থানীয় mock সার্ভারে চালানো: সফল, inactive, ভুল secret (401), সার্ভার 500, JSON নয়, secret নেই, http URL, ছোট secret — ৮টি দৃশ্য। **আসল GitHub runner-এ চালানো হয়নি** |
| Notification Retry | **Untested** (এখানে) | Rust queue চালানো যায়নি। Python push retry (পুরোনো সিস্টেম) পাস |
| HQM Regression | পাস | `test_hybrid` (১৭) পুরো suite-এ পাস; `hqg_grouping_test.js` পাস; `hybrid-question-maker/` হুবহু অপরিবর্তিত |

অন্যান্য regression: IST (`test_ist_timezone`), migration (`test_migrations_upgrade`, `test_backend`), Chat (`test_chat`, `test_chat_stage5`, `test_chat_status_engine`), Branding/Phase 1 (`test_phase1_rebrand`), Announcement TTL ৩ দিন — সব পাস।

## নতুন টেস্ট কী প্রমাণ করে

`tests/test_chat_engine_phase2.py` (১৬): TwoUserChat ৩, BrowserTimeoutSetting ৩, EnvExample ১, WorkerWorkflow ৫, EngineContractAndWiring ৪।
`tests/js/engine_timeout.test.js` (৬): timeout `.env` মান থেকে; default ৮ সেকেন্ড; ২–৩০ ক্ল্যাম্প; আটকে যাওয়া কল বাতিল; সফল কলে timer পরিষ্কার; ব্যর্থতার পর back-off (৩টির জায়গায় ১টি অনুরোধ)।

যাচাই: ফিক্সের আগের `chat.js` দিয়ে `engine_timeout.test.js` চালালে প্রথম assertion-এই ব্যর্থ হয়; ফিক্সের পরে পাস।

## যা যাচাই করা যায়নি (মিথ্যা পাস দেখানো হয়নি)
- Go/Rust কোড compile হয় কি না; Go/Rust টেস্ট; MongoDB-তে index/duplicate/concurrency আচরণ।
- আসল Vercel: Rust runtime build, `vercel.json` rewrite-এ পাথ, cold start সময়, Cron।
- MongoDB Atlas সংযোগ, network access, timeout।
- আসল Android/ব্রাউজারে টিক রং, presence, push।
- GitHub Actions-এর আসল schedule চালানো।
- Rust Notification Sender আসল push সার্ভিসে (তাই ডিফল্ট OFF)।
- jsdom-ভিত্তিক ছয়টি DOM টেস্ট।

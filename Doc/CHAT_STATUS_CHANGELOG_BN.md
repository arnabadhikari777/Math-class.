# CHAT STATUS — Phase 2 Changelog

ভিত্তি: `Math-class_phase1.zip` (একমাত্র base)। সাইটের নাম "Unpredictable Class" অপরিবর্তিত।

## সৎ সারকথা (আগে এটা পড়ুন)

- `chat-status-engine/` আগে থেকেই বড় আকারে তৈরি ছিল: Go presence (online/offline, heartbeat, last seen, একাধিক ডিভাইস), Rust receipts (sent/delivered/seen), Rust notification queue + retry + attempt history, JWT যাচাই, rate limit, health endpoint, Unpredictable Class-এর Python token মডিউল, chat.js-এর engine client, লাল Seen টিক।
- এই Phase-এ আমি সবটা **অডিট** করেছি এবং যা সত্যিই ঘাটতি/ভুল পেয়েছি শুধু সেটুকু ঠিক করেছি। যে Function ভালো ছিল Rewrite করিনি।
- **এই পরিবেশে Go, Rust ও MongoDB নেই এবং নেটওয়ার্ক বন্ধ।** তাই Go/Rust কোড আমি compile বা চালাতে পারিনি। সেজন্য **Go/Rust-এর কোড একটি অক্ষরও বদলাইনি** (`go-engine/`, `rust-engine/`, `api/`, `Cargo.*`, `go.*`, `vercel.json` বাইট-বাই-বাইট অপরিবর্তিত যাচাই করা)। যেসব কাজ Go/Rust বদলে করার ছিল, সেগুলো নিচে "বাকি" অংশে আছে।
- Go/Rust টেস্ট আগের রিপোর্ট (`chat-status-engine/docs/CHAT_STATUS_ENGINE_BUG_REPORT_BN.md`) অনুযায়ী আসল MongoDB-তে পাস হয়েছিল বলে লেখা আছে। **আমি সেগুলো এখানে আবার চালাইনি, তাই সেই ফলাফল আমার যাচাই করা নয়।**

## যা বদলেছে (৬টি ফাইল পরিবর্তিত + ২টি নতুন টেস্ট)

| ফাইল | পরিবর্তন | কেন |
|---|---|---|
| `static/js/chat.js` | Engine client-এর প্রতিটি কলে `AbortController` timeout; সময় পার হলে call বাতিল, back-off, সাধারণ Chat চলতে থাকে | আগে কোনো timeout ছিল না: Vercel cold start বা নেটওয়ার্ক আটকে গেলে heartbeat/presence কল ঝুলে থাকত ও জমত |
| `backend/config.py` | নতুন `CHAT_STATUS_REQUEST_TIMEOUT_SECONDS` (default 8, সীমা 2–30, ভুল মানে 8) | Timeout `.env` থেকে নিয়ন্ত্রণ |
| `backend/services/chat_status_token.py` | `public_config()`-এ `request_timeout_seconds` যোগ (secret নয়) | মানটা ব্রাউজারে পৌঁছাতে |
| `.env.example` | (১) **Bug:** শেষে `EMAIL_SENDER_NAME`, `VAPID_PRIVATE_KEY`, `VAPID_CLAIMS_EMAIL` দ্বিতীয়বার **খালি মানসহ** ছিল। `.env`-এ পরের লাইন জেতে, তাই আসল VAPID private key চুপচাপ ফাঁকা হয়ে যেত (push বন্ধ)। ডুপ্লিকেট সরানো হয়েছে। (২) `CHAT_STATUS_REQUEST_TIMEOUT_SECONDS` ডকুমেন্ট করা | |
| `.github/workflows/notification-worker.yml` (+ `chat-status-engine/.github/...` একই কপি) | নিচে বিস্তারিত | |
| `tests/test_chat_engine_phase2.py` (নতুন, ১৬টি) | নিচে | |
| `tests/js/engine_timeout.test.js` (নতুন, ৬টি) | নিচে | |

### GitHub Actions Worker — কী উন্নত হলো
আগে ছিল শুধু একটা `curl -fsS`। এখন:
- Secret না থাকলে, `CHAT_ENGINE_URL` `https://` না হলে, বা secret ৩২ অক্ষরের কম হলে **worker ডাকাই হয় না** (authentication ছাড়া চলে না)।
- Secret কমান্ড লাইনে নয়, curl-এর stdin দিয়ে যায়; আউটপুটে কখনো ছাপা হয় না।
- `permissions: {}` (repo-তে কোনো অ্যাক্সেস নেই), `concurrency` (দুটো run একসাথে নয়), `timeout-minutes: 3`।
- নেটওয়ার্ক ত্রুটিতে ২ বার retry; HTTP 401/403 হলে স্পষ্ট বার্তা (secret মেলেনি); অন্য ত্রুটিতে red।
- Notification বন্ধ থাকলে (`{"active": false}`) run সবুজ থাকে, একটি notice দেয়।
- সক্রিয় থাকলে counters ছাপে (`processed, sent, retried, failed, skipped, expired, gone`) এবং `failed > 0` হলে warning দেয়।
- কমেন্টে স্পষ্ট লেখা: GitHub schedule **best-effort**, real-time delivery-র বিকল্প নয়।
- Pending/Failed retry, duplicate আটকানো (এক job-attempt = এক push), attempt history, expired বাদ দেওয়া — এগুলো **Rust worker-এর ভেতরে আগে থেকেই আছে**; workflow শুধু সেটাকে নিরাপদে ডাকে।

### নতুন টেস্ট
- `test_chat_engine_phase2.py`: দুই ছাত্রের আসল Chat API দিয়ে Engine OFF ও ON দুই অবস্থায় sent → delivered → seen এবং reload-এর পরেও seen থাকা; ভুল Engine কনফিগে শুধু Engine বন্ধ; timeout কনফিগ; `.env.example`-এ ডুপ্লিকেট কী নেই; workflow কাঠামো ও তার শেল-স্ক্রিপ্ট একটি স্থানীয় mock worker সার্ভারের বিরুদ্ধে চালানো (সফল, inactive, ভুল secret, সার্ভার error, secret/URL যাচাই); Go/Rust/Python token claim-এর মিল ও `vercel.json` ফাইল-সংযোগ (শুধু কোড পড়ে মেলানো)।
- `engine_timeout.test.js`: jsdom ছাড়াই chat.js-এর Engine অংশ vm-এ চালিয়ে timeout, ক্ল্যাম্প (2–30), timer পরিষ্কার, back-off যাচাই। **ফিক্সের আগের chat.js-এর বিরুদ্ধে এটি ব্যর্থ হয়, ফিক্সের পরে পাস** (যাচাই করা হয়েছে)।

## নিয়ম মানা হয়েছে কি না
- SQLite message/attachment storage, `backend/db/` migration: অপরিবর্তিত। MongoDB-তে কোনো message/attachment যায় না।
- পুরোনো Chat Engine সরানো হয়নি; Engine OFF/ব্যর্থ হলে পুরোনো Chat চলে (টেস্টে যাচাই)।
- `CHAT_STATUS_ENABLED=0` ডিফল্ট; `CHAT_NOTIFICATION_ENABLED=false` ডিফল্ট; `CHAT_PUSH_SENDER=python` ডিফল্ট। পুরোনো Push ও শিক্ষকের Announcement ৩ দিনের TTL অপরিবর্তিত (টেস্টে যাচাই)।
- Hybrid Question Maker: ফোল্ডার হুবহু অপরিবর্তিত।
- নতুন Frontend নেই, নতুন dependency নেই।
- কোনো Feature বাদ যায়নি।

## পরিবর্তিত ফাইলের তালিকা
`.env.example`, `.github/workflows/notification-worker.yml`, `chat-status-engine/.github/workflows/notification-worker.yml`, `backend/config.py`, `backend/services/chat_status_token.py`, `static/js/chat.js`, নতুন: `tests/test_chat_engine_phase2.py`, `tests/js/engine_timeout.test.js`, `CHAT_STATUS_CHANGELOG_BN.md`, `CHAT_STATUS_TEST_REPORT_BN.md`, `CHAT_STATUS_DEPLOYMENT_GUIDE_BN.md`।

## অসম্পূর্ণ / বাকি (স্পষ্টভাবে)
1. **Go ও Rust কোড compile/চালানো হয়নি।** Go 1.22+ ও Rust toolchain আছে এমন পরিবেশে `chat-status-engine/scripts/run_tests.sh` (একটা MongoDB লাগে) চালিয়ে নিন। ব্যর্থ হলে আমাকে আউটপুট দিন।
2. **Vercel-এ আসল deploy হয়নি।** বিশেষত: (ক) Rust runtime (`vercel_runtime 2.x`, `[[bin]]`) আসলে build হচ্ছে কি না, (খ) `vercel.json` rewrite-এ `/api/presence/heartbeat` ও `/api/receipts/events` পাথের শেষ অংশ ফাংশনে সঠিকভাবে পৌঁছাচ্ছে কি না — Deployment Guide-এর smoke test দিয়ে যাচাই করুন।
3. **MongoDB Atlas-এ আসল পরীক্ষা হয়নি**: connection reuse, cold start-এর সময়, Atlas network access।
4. **Android ডিভাইসে push/PWA** যাচাই হয়নি; Rust Notification Sender আসল push সার্ভিসে কখনো পরীক্ষা হয়নি — তাই ডিফল্ট OFF।
5. Go/Rust-এ এখনও সম্ভাব্য উন্নতি (আমি ছুঁইনি কারণ compile করতে পারিনি): rate limit প্রতি serverless instance-এ আলাদা (instance-এর মধ্যে শেয়ার হয় না); Vercel Hobby-র নিজস্ব Cron দিনে একবার — তাই ৫ মিনিটের retry-র জন্য GitHub Actions লাগে এবং সেটি best-effort।
6. jsdom-ভিত্তিক DOM টেস্ট (`chat_engine.dom.test.js` সহ) এখানে চলেনি (jsdom নেই)।

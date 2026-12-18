# CHAT STATUS — Deployment Guide (Phase 2)

এই গাইডে আছে: Vercel, PythonAnywhere, GitHub Actions, প্রথম-deploy smoke test, Notification হস্তান্তর, **Rollback**। বিস্তারিত ব্যাখ্যা/ছবি: `chat-status-engine/DEPLOYMENT_GUIDE_BN.md`।

> **সতর্কতা:** Go/Rust কোড আমি compile করতে পারিনি এবং আসল Vercel/Atlas/ফোনে কিছু চালাইনি (`CHAT_STATUS_TEST_REPORT_BN.md` দেখুন)। তাই প্রথম deploy-এ নিচের smoke test-গুলো বাধ্যতামূলক। সাইট **আগের মতোই** চলবে যতক্ষণ `CHAT_STATUS_ENABLED=0`।

## ০. আগে যা লাগবে
- MongoDB Atlas অ্যাকাউন্ট (ফ্রি M0 চলবে), Vercel অ্যাকাউন্ট, GitHub repository।
- দুটি secret (৩২+ অক্ষর, আলাদা): `CHAT_STATUS_JWT_SECRET` এবং `CHAT_NOTIFICATION_WORKER_SECRET`।
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`
- Secret কখনো GitHub-এ commit করবেন না; ব্রাউজারে শুধু API URL ও interval যায়, secret নয়।

## ১. MongoDB Atlas
1. Cluster → Database Access → একটি database user (শক্ত পাসওয়ার্ড)।
2. Network Access: Vercel-এর IP স্থির নয়, তাই সাধারণত `0.0.0.0/0` দিতে হয়; তাই পাসওয়ার্ড শক্ত রাখুন (এটা একটি বাস্তব ট্রেড-অফ)।
3. Connection string: `mongodb+srv://USER:PASSWORD@cluster.xxxxx.mongodb.net/`।
4. Database আলাদা রাখুন (HQM-এর database থেকে): নাম `chat_status_engine`।

## ২. Vercel
1. **Add New Project** → repo ইমপোর্ট। Unpredictable Class repo-র ভেতরে থাকলে **Root Directory = `chat-status-engine`**। Framework Preset: **Other**।
2. Environment Variables (Production) — মান `chat-status-engine/.env.example` থেকে:
   - `CHAT_STATUS_ENABLED=true`, `CHAT_STATUS_RECEIPTS_ENABLED=true`
   - `CHAT_NOTIFICATION_ENABLED=false` ← **প্রথম deploy-এ false-ই থাকবে**
   - `CHAT_STATUS_MONGODB_URI` (secret), `CHAT_STATUS_DATABASE_NAME=chat_status_engine`
   - `CHAT_STATUS_JWT_SECRET` ← **PythonAnywhere-এর সাথে হুবহু এক**
   - `CHAT_STATUS_ISSUER=arnab-math-class`, `CHAT_STATUS_AUDIENCE=chat-status-engine` ← PythonAnywhere-এর সাথে এক (এই মান ইচ্ছাকৃতভাবে পুরোনো নামে; বদলাবেন না)
   - `CHAT_STATUS_CORS_ORIGINS=https://YOURNAME.pythonanywhere.com` (একদম origin, শেষে `/` নয়, `*` নয়)
   - `CHAT_NOTIFICATION_WORKER_SECRET` ও `CRON_SECRET` — একই মান
3. Deploy করুন। **Build log-এ Go ও Rust দুটোই সফল হয়েছে কি না দেখুন।** Rust build ব্যর্থ হলে লগ আমাকে দিন; ওই অবস্থায় শুধু Rust ফাংশন (receipts, notifications, worker) অচল থাকবে, Go presence আলাদা।
4. `vercel.json` ইতিমধ্যে `/api/presence/*`, `/api/receipts/*`, `/api/notifications/*`, `/api/worker`, `/api/health` rewrite করে এবং দিনে একবার Cron (Hobby-র সীমা) চালায়।

### প্রথম smoke test (টার্মিনালে; `ENGINE` = আপনার Vercel URL)
```
curl -s $ENGINE/api/health           # আশা: "enabled":true, "config_valid":true, "mongo_ok":true
curl -s $ENGINE/api/health/rust      # আশা: "ok":true, "mongo_ok":true, "notification_delivery_enabled":false
curl -s -i -X POST $ENGINE/api/presence/heartbeat   # আশা: 401 (টোকেন ছাড়া ঢুকতে পারে না)
```
`mongo_ok:false` হলে: Atlas user/পাসওয়ার্ড, Network Access, `CHAT_STATUS_MONGODB_URI` দেখুন। `config_valid:false` হলে Vercel ভেরিয়েবল দেখুন (মান ছাপা হয় না, শুধু কোন ভেরিয়েবল ভুল সেটা লগে থাকে)।

## ৩. PythonAnywhere
1. `.env`-এ যোগ করুন (বা `.env.example`-এর ওই অংশ কপি):
```
CHAT_STATUS_ENABLED=1
CHAT_STATUS_API_URL=https://YOUR-ENGINE.vercel.app
CHAT_STATUS_JWT_SECRET=<Vercel-এর সাথে এক মান>
# ঐচ্ছিক:
# CHAT_STATUS_REQUEST_TIMEOUT_SECONDS=8     # ব্রাউজার একটি Engine কলের জন্য কত সেকেন্ড অপেক্ষা করবে (2-30)
```
2. Web ট্যাবে **Reload**। ভুল মান থাকলে সাইট ভাঙে না: শুধু Engine বন্ধ হয় এবং error log-এ স্পষ্ট লাইন লেখা হয়।
3. `CHAT_PUSH_SENDER` **যোগ করবেন না** (ডিফল্ট `python`)। পুরোনো Push ও শিক্ষকের Announcement-এর ৩ দিনের TTL যেমন ছিল তেমনই।
4. `.env`-এ `EMAIL_SENDER_NAME=Unpredictable Class` আছে কি দেখে নিন (Phase 1 নোট)।

### দুই অ্যাকাউন্টে যাচাই (A ও B, আলাদা ডিভাইস/ব্রাউজার)
1. A→B মেসেজ: A-তে **১টি ধূসর টিক** (Sent)।
2. B-এর অ্যাপে মেসেজ লোড হলে A-তে **২টি ধূসর টিক** (Delivered)।
3. B চ্যাট খুললে A-তে **২টি লাল টিক** (Seen)। রিলোড/অন্য ডিভাইসে ফিরলেও লাল থাকবে।
4. B ট্যাব খোলা থাকলে A-তে B "online"; ট্যাব বন্ধ করলে অল্প পরে "last seen"।
5. B Settings-এ "Last seen দেখাও" বন্ধ করলে A আর B-এর online/last seen দেখবে না।
6. B-এর দুই ডিভাইস: একটি বন্ধ করলেও অন্যটি খোলা থাকলে B online থাকে।
7. ব্রাউজার DevTools → Network: Engine কল `Authorization: Bearer` সহ যায়; URL-এ টোকেন নেই; `…/api/presence/heartbeat` 200।
এগুলোর কোনোটা না মিললে: নিচের Rollback করুন এবং লক্ষণ জানান। **এই ধাপগুলো আমি আসল সিস্টেমে চালাইনি।**

## ৪. GitHub Actions Worker (Setup Guide)
> Worker কেবল তখনই কিছু করে যখন Vercel-এ `CHAT_NOTIFICATION_ENABLED=true`। এখন false, তাই worker `{"active": false}` বলবে এবং run সবুজ থাকবে।

1. Repo → Settings → Secrets and variables → Actions → **New repository secret**:
   - `CHAT_ENGINE_URL` = `https://YOUR-ENGINE.vercel.app` (https, শেষে `/` না দিলেও চলে)
   - `CHAT_WORKER_SECRET` = Vercel-এর `CHAT_NOTIFICATION_WORKER_SECRET`-এর **হুবহু** মান
2. Workflow ফাইল GitHub শুধু **repo-র মূল** `.github/workflows/`-এ চালায়। এই প্রজেক্টে মূলে আছে `.github/workflows/notification-worker.yml` (প্রতি ৫ মিনিটে `*/5 * * * *`)। `chat-status-engine/` আলাদা repo হলে তার ভেতরের কপি (`chat-status-engine/.github/workflows/...`) ব্যবহার হবে — দুটো একই।
3. Actions ট্যাব → **chat-notification-worker** → **Run workflow** দিয়ে একবার হাতে চালান। আশা: লগে `worker HTTP status: 200` এবং `::notice::Worker is inactive` (এখন) অথবা `worker summary: …` (notification চালু হলে)।
4. ব্যর্থ হলে লগের বার্তা: `refused the secret (HTTP 401)` = দুই secret মেলেনি; `must both be set` = GitHub secret নেই; `must start with https://`; `shorter than 32`।
5. **সীমা:** GitHub schedule best-effort — দেরি হতে পারে, ভিড়ে বাদও পড়তে পারে, ৬০ দিন repo-তে কোনো কার্যকলাপ না থাকলে বন্ধ হয়ে যায়। এটি real-time push-এর বিকল্প নয়। Vercel Hobby-র নিজস্ব Cron দিনে একবার চলে (backup)।

## ৫. Notification হস্তান্তর (এখন করবেন না)
প্রথম deploy-এ Python-ই push পাঠায়। Rust sender চালু করতে হলে **আগে** আসল ফোনে পরীক্ষা করুন, তারপর:
1. Vercel-এ `CHAT_VAPID_PUBLIC_KEY`, `CHAT_VAPID_PRIVATE_KEY` (`scripts/vapid_key_to_raw.py` দিয়ে raw রূপ), `CHAT_VAPID_CLAIMS_EMAIL` দিন — PythonAnywhere-এর `VAPID_*`-এর **একই key pair**।
2. Vercel-এ `CHAT_NOTIFICATION_ENABLED=true` → Redeploy।
3. একটি টেস্ট ছাত্রের ফোনে push আসছে কি দেখুন (ফোন লক অবস্থায়ও)।
4. তারপর PythonAnywhere `.env`-এ `CHAT_PUSH_SENDER=rust` → Reload। (তখন Python চ্যাট push পাঠায় না — ডুপ্লিকেট আটকাতে। অন্য সব push (note, test, doubt, announcement) Python-ই পাঠায়।)
5. দুইবার push এলে সঙ্গে সঙ্গে `CHAT_PUSH_SENDER` লাইন মুছে Reload।

## ৬. Rollback (ধাপে ধাপে, দ্রুত থেকে পূর্ণ)
1. **সবচেয়ে দ্রুত (১ মিনিট):** PythonAnywhere `.env`-এ `CHAT_STATUS_ENABLED=0` → Web ট্যাবে Reload। এতে পুরোনো Chat সম্পূর্ণ আগের মতো; ব্রাউজার আর Engine ডাকে না; SQLite-এর মেসেজ/টিক অক্ষত (টিক SQLite-এই সংরক্ষিত)।
2. Rust push চালু করে থাকলে আগে: `CHAT_PUSH_SENDER=rust` লাইন মুছুন (Python push ফিরে আসবে), Vercel-এ `CHAT_NOTIFICATION_ENABLED=false`।
3. Vercel Engine বন্ধ: `CHAT_STATUS_ENABLED=false` (সব ফাংশন "disabled" বলবে) অথবা Vercel-এ আগের deployment **Promote**।
4. GitHub Actions: Actions ট্যাব → workflow → **Disable workflow**।
5. MongoDB মুছতে হবে না; Engine বন্ধ থাকলে ডেটা অচল পড়ে থাকে। চাইলে Atlas থেকে `chat_status_engine` database মুছতে পারেন (শুধু presence/receipt/queue আছে; মেসেজ বা ফাইল নেই)।
6. কোড ফেরত: Phase 1 ZIP (`Math-class_phase1.zip`)-এর ফাইল দিয়ে `static/js/chat.js`, `backend/config.py`, `backend/services/chat_status_token.py`, `.env.example` পুনরুদ্ধার। এটি বাধ্যতামূলক নয় — (১) নম্বরই যথেষ্ট।

## ৭. এখনও বাকি (deploy-এর আগে/পরে)
- Go ও Rust টেস্ট: Go 1.22+/cargo/MongoDB আছে এমন পরিবেশে `chat-status-engine/scripts/run_tests.sh`।
- Vercel-এ Rust build সফল কি না, rewrite-এর পাথ, cold start-এ প্রথম অনুরোধের সময় (ব্রাউজার ৮ সেকেন্ড পরে হাল ছেড়ে সাধারণ Chat-এ ফেরে — আপনি `CHAT_STATUS_REQUEST_TIMEOUT_SECONDS` বাড়াতে পারেন)।
- Android ডিভাইসে টিক/presence/push যাচাই।
- Rust Notification Sender-এর আসল push পরীক্ষা।

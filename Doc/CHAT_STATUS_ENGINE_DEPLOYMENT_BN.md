# Chat Status Engine — ডিপ্লয়মেন্ট গাইড (বাংলা)

> সংক্ষেপে: চ্যাট মেসেজ, অ্যাটাচমেন্ট, কনভার্সেশন — সবই আগের মতো **PythonAnywhere + SQLite**-এ থাকে।
> নতুন আলাদা একটা **Vercel প্রজেক্ট** (Go + Rust) শুধু এগুলো সামলায়: **Online / Last Seen**, **✓ ✓✓ লাল-✓✓ টিক**, আর (ঐচ্ছিক) **নোটিফিকেশন রিট্রাই কিউ**।
> Engine বন্ধ থাকলে, ভুল কনফিগ থাকলে বা Vercel/MongoDB ডাউন থাকলে — পুরোনো চ্যাট হুবহু আগের মতো চলে। মেসেজ পাঠানো/পাওয়া কখনো আটকায় না।

---

## ১. কে কোথায় কী করে

```
Browser (ছাত্র)
  │  ① লগইন করা অবস্থায়  GET /api/chat/status-token   ──►  PythonAnywhere (Flask)   [মেসেজ/SQLite/অনুমতি/প্রাইভেসি এখানেই]
  │      ◄── ৫ মিনিটের signed token + শুধু public কনফিগ (API url, interval)
  │  ② সেই token দিয়ে (Authorization: Bearer ...)
  └────────────────────────────────────────────────►  Vercel প্রজেক্ট (একটাই)
                                                        ├─ Go   : /api/presence/*   (online, last seen, heartbeat)
                                                        ├─ Rust : /api/receipts/*   (sent / delivered / seen)
                                                        ├─ Rust : /api/notifications/*, /api/worker  (ঐচ্ছিক, ডিফল্ট বন্ধ)
                                                        └─ MongoDB Atlas  (ডাটাবেস: chat_status_engine)
```

- PythonAnywhere থেকে Vercel-এ **কোনো outbound রিকোয়েস্ট যায় না** — ব্রাউজারই সরাসরি Vercel-এর সাথে কথা বলে। তাই PythonAnywhere ফ্রি-র whitelist সমস্যা নেই।
- JWT secret, MongoDB পাসওয়ার্ড, VAPID private key, worker secret — কোনোটাই ব্রাউজারে যায় না।
- মেসেজের লেখা/ফাইল MongoDB-তে **কখনো** রাখা হয় না।

### কোন ভেরিয়েবল কোথায়

| কোথায় | কী | তালিকা |
|---|---|---|
| **PythonAnywhere** (`.env`) | `CHAT_STATUS_ENABLED`, `CHAT_STATUS_API_URL`, `CHAT_STATUS_JWT_SECRET` (+ ঐচ্ছিক সময়/`CHAT_PUSH_SENDER`) | প্রজেক্টের `.env.example`-এর শেষ অংশ |
| **Vercel** (Project → Settings → Environment Variables) | MongoDB URI, একই JWT secret, CORS origin, (ঐচ্ছিক) VAPID + worker secret | `chat-status-engine/.env.example` |
| **MongoDB Atlas** | কোনো ভেরিয়েবল নয় — শুধু ডাটাবেস ইউজার + নেটওয়ার্ক অ্যাক্সেস | নিচে ধাপ ২ |

> দুই জায়গার `CHAT_STATUS_JWT_SECRET` **হুবহু এক** হতে হবে। (৩২+ অক্ষর)

---

## ২. ধাপে ধাপে সেটআপ

### ধাপ ১ — secret বানান (নিজের কম্পিউটারে/PythonAnywhere কনসোলে)
```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"      # CHAT_STATUS_JWT_SECRET (এটা দুই জায়গায় বসবে)
```
(নোটিফিকেশন Vercel থেকে পাঠাতে চাইলে আরেকটা আলাদা secret বানান: `CHAT_NOTIFICATION_WORKER_SECRET`।)

### ধাপ ২ — MongoDB Atlas
1. ফ্রি M0 cluster বানান (বা আগের cluster-এ নতুন ডাটাবেস ব্যবহার করুন)।
2. **Database Access** → নতুন ইউজার (শক্ত পাসওয়ার্ড), role: `readWrite` শুধু `chat_status_engine` ডাটাবেসে।
3. **Network Access** → Vercel Hobby-র IP স্থির নয়, তাই `0.0.0.0/0` দিতে হয়। এর ঝুঁকি কমাতে: শক্ত পাসওয়ার্ড, শুধু একটা ডাটাবেসে `readWrite`, আর অন্য কিছুর সাথে একই ইউজার ব্যবহার করবেন না।
4. **Connect → Drivers** থেকে `mongodb+srv://...` স্ট্রিং নিন।
5. কালেকশন/ইনডেক্স হাতে বানাতে হবে না — Engine প্রথম রিকোয়েস্টে নিজেই বানায় (`user_presence`, `user_connections`, `message_receipts`, `notification_queue`, `notification_attempts`, `device_subscriptions`, `event_deduplication`, `engine_metadata`)।

### ধাপ ৩ — Vercel প্রজেক্ট (একটাই)
1. `chat-status-engine/` ফোল্ডারটা নিজের GitHub রিপোজিটরিতে দিন (আলাদা repo ভালো; Unpredictable Class repo-র ভেতরে রাখলে Vercel-এ **Root Directory = `chat-status-engine`** দিন)।
2. **একবার** নিজের কম্পিউটারে চালান (Go-র `go.sum` বানাতে — এই sandbox-এ ইন্টারনেট সীমাবদ্ধ থাকায় আমি বানাতে পারিনি):
   ```bash
   cd chat-status-engine && go mod tidy && git add go.sum && git commit -m "go.sum"
   ```
   (`Cargo.lock` দেওয়া আছে।)
3. Vercel → **Add New Project** → repo ইমপোর্ট → Framework: *Other*।
4. Environment Variables-এ `.env.example` অনুযায়ী বসান। ন্যূনতম:
   ```
   CHAT_STATUS_ENABLED=true
   CHAT_STATUS_MONGODB_URI=mongodb+srv://...
   CHAT_STATUS_JWT_SECRET=<ধাপ ১>
   CHAT_STATUS_CORS_ORIGINS=https://YOURNAME.pythonanywhere.com
   CHAT_NOTIFICATION_ENABLED=false
   ```
5. Deploy। তারপর ব্রাউজারে খুলুন:
   - `https://YOUR-ENGINE.vercel.app/api/health` → `"mongo_ok": true, "config_valid": true`
   - `https://YOUR-ENGINE.vercel.app/api/health/rust` → একই
   (কোনো secret/URI এতে ছাপা হয় না; ভুল হলে HTTP 503।)

### ধাপ ৪ — PythonAnywhere
`.env`-এ যোগ করুন:
```
CHAT_STATUS_ENABLED=1
CHAT_STATUS_API_URL=https://YOUR-ENGINE.vercel.app
CHAT_STATUS_JWT_SECRET=<একই secret>
```
→ **Web ট্যাবে Reload**। কোনো মান ভুল হলে site বন্ধ হয় না; Error log-এ পরিষ্কার লাইন আসে (`Chat Status Engine is switched OFF because ...`) এবং শুধু Engine বন্ধ থাকে।

> Content-Security-Policy-তে `connect-src`-এ আপনার Vercel origin নিজে থেকে যোগ হয় (শুধু Engine চালু থাকলে)।

### ধাপ ৫ — ব্রাউজারে যাচাই (দুটো আলাদা ছাত্র অ্যাকাউন্ট A, B, যাদের মধ্যে চ্যাট আছে)
| পরীক্ষা | প্রত্যাশিত |
|---|---|
| A মেসেজ পাঠাল | A-র বাবলে **১টা ধূসর ✓** |
| B অ্যাপ খুলল (চ্যাট না খুলেই, যেকোনো পেজে) | A-র মেসেজে **২টা ধূসর ✓✓** |
| B চ্যাট খুলে মেসেজ পড়ল | A-র মেসেজে **২টা লাল ✓✓** (চ্যাট লিস্টের প্রিভিউতেও লাল) |
| B-র ট্যাব বন্ধ | কিছুক্ষণের মধ্যে A-র কাছে B "offline / last seen ..." |
| B দুটো ডিভাইসে, একটা বন্ধ | B এখনো "online" |
| B Settings-এ "Last seen দেখাও" বন্ধ করল | A আর B-র online/last seen দেখে না |
| Vercel-এর `CHAT_STATUS_ENABLED=false` | চ্যাট আগের মতোই চলে, শুধু Engine-এর বাড়তি ফিচার নেই |

---

## ৩. টিক ও প্রাইভেসি — কীভাবে কাজ করে

- **Sent** (১ ধূসর) = Unpredictable Class backend মেসেজটা SQLite-এ সফলভাবে সেভ করেছে।
- **Delivered** (২ ধূসর) = প্রাপকের অ্যাপ মেসেজটা সত্যিই লোড/সিঙ্ক করেছে। **Push provider "accepted" বললেই Delivered হয় না।**
- **Seen** (২ **লাল**) = প্রাপক সত্যিই মেসেজ খুলে পড়েছে।
- কোনো মেসেজ কখনো Seen → Delivered/Sent-এ ফিরে যায় না।

**একটাই সত্যের উৎস:** SQLite-এর `chat_messages.status`। Unpredictable Class backend SQLite-এ অবস্থা লেখার **পরেই** প্রাপক/প্রেরকের জন্য signed event token দেয় (token-এ থাকে: কে, কোন message, কোন conversation, sender, recipient, কোন action)। Engine শুধু সেই token মানে — ব্রাউজারের পাঠানো sender/recipient/conversation ID সে বিশ্বাস করে না। তাই MongoDB-র receipt SQLite-কে ছাড়িয়ে যেতে পারে না। স্ক্রিনে দেখানো হয় `max(SQLite, MongoDB)`; Engine পিছিয়ে থাকলেও সমস্যা নেই, আর পরের বার চ্যাট খুললে অ্যাপ নিজে থেকে আবার জানিয়ে দেয়।

**Last Seen প্রাইভেসি:** আগের মতোই Settings-এর "Last seen দেখাও" (`chat_show_last_seen`) একমাত্র নিয়ম। Engine-এর জন্য আলাদা কোনো সেটিং নেই। এই সেটিং Unpredictable Class-এর signed token-এ ঢুকে Engine-এ যায়; ব্রাউজার নিজে কিছু বলতে পারে না।
- কে কার status দেখতে পারবে: শুধু যাদের সাথে চ্যাট আছে (token-এ সর্বোচ্চ ৩০০ জন)। অন্য কোনো ID দিলে "দেখা যাচ্ছে না" — ঠিক যেমন প্রাইভেট ছাত্রের বেলায়; তাই ID যাচাই করার সুযোগ নেই।
- **সীমাবদ্ধতা:** কেউ প্রাইভেসি বন্ধ করলে Engine সেটা তার পরের heartbeat/token (সর্বোচ্চ ~৫ মিনিট) থেকে জানে। Unpredictable Class-এর নিজস্ব পথে (পুরোনো `peer.online/last_seen`) পরিবর্তন সাথে সাথেই কাজ করে, আর ব্রাউজার Engine-এর তথ্য শুধু তখনই যোগ করে যখন Unpredictable Class নিজেও সেটা দেখানোর অনুমতি দিয়েছে (`peer.shared`)।

**View-as (শিক্ষক ছাত্র হিসেবে দেখছেন):** token `read-only` হয়; Engine heartbeat, disconnect, receipt আপডেট — সব প্রত্যাখ্যান করে। শুধু পড়া যায়।

---

## ৪. নোটিফিকেশন — কে পাঠায়? (সৎ ব্যাখ্যা)

**ডিফল্ট (প্রস্তাবিত): Python পাঠায়, Vercel পাঠায় না।**
`backend/services/push_service.py` ও outbox/retry **অপরিবর্তিত**। Teacher Announcement ও অন্য সব নোটিফিকেশন, এবং `ANNOUNCEMENT_PUSH_TTL_SECONDS` (৩ দিন) — কিছুই বদলায়নি।

Rust-এ সত্যিকারের Web Push (RFC 8291 এনক্রিপশন + RFC 8292 VAPID) বানানো আছে এবং লোকাল mock push সার্ভার ও RFC টেস্ট-ভেক্টরে যাচাই করা, কিন্তু **আসল Google/Mozilla/Apple push সার্ভারে আমি পরীক্ষা করতে পারিনি**। তাই এটা ডিফল্ট বন্ধ (`CHAT_NOTIFICATION_ENABLED=false`) — বন্ধ থাকলে worker কিছুই করে না, কোনো "success" দেখায় না।

### Rust-কে চ্যাট নোটিফিকেশন দিতে চাইলে (ঐচ্ছিক, শুধু Chat-এর জন্য)
1. PythonAnywhere-এর `VAPID_PRIVATE_KEY` রূপান্তর করুন (Vercel-এ **একই** key pair লাগবে, নইলে পুরোনো subscription কাজ করবে না):
   ```bash
   python chat-status-engine/scripts/vapid_key_to_raw.py "<VAPID_PRIVATE_KEY>"
   ```
2. Vercel-এ বসান: `CHAT_NOTIFICATION_ENABLED=true`, `CHAT_VAPID_PUBLIC_KEY`, `CHAT_VAPID_PRIVATE_KEY`, `CHAT_VAPID_CLAIMS_EMAIL`, `CHAT_NOTIFICATION_WORKER_SECRET` (এবং একই মান `CRON_SECRET`)।
3. PythonAnywhere-এ `CHAT_PUSH_SENDER=rust` → Reload। তখন:
   - Python চ্যাট মেসেজের ফোন-push **পাঠায় না** (bell ঘণ্টা-তালিকা আগের মতো থাকে) → একই মেসেজে দুবার নোটিফিকেশন আসে না।
   - প্রেরকের ব্রাউজার signed `notify` token Vercel-কে দেয়; প্রাপকের ব্রাউজার নিজের push subscription Vercel-এ নিবন্ধন করে।
   - প্রাপকের Settings-এর `notif_push`/`notif_chat` বন্ধ থাকলে token-ই দেওয়া হয় না।
4. **ঝুঁকি:** এই মোডে Vercel ডাউন থাকলে ফোন-push যাবে না (Python fallback নেই — নইলে ডুপ্লিকেট হতো)। ফেরত যেতে: `CHAT_PUSH_SENDER=python` → Reload।

### রিট্রাই আসলে কীভাবে চলে (Vercel Hobby-র বাস্তবতা)
Vercel-এর ডকুমেন্টেশন (যাচাই করা): **Hobby-তে Cron দিনে সর্বোচ্চ ১ বার, সময় ±৫৯ মিনিট**; এর চেয়ে ঘন expression দিলে deploy-ই ব্যর্থ হয়। তাই:
1. **Piggyback (সবসময় আছে):** প্রতিটা নতুন নোটিফিকেশন enqueue-এর সময় Engine সর্বোচ্চ ৫টা মেয়াদোত্তীর্ণ-retry কাজও চালিয়ে দেয়। (ক্লাস সক্রিয় থাকলে retry প্রায় সাথে সাথেই হয়।)
2. **Vercel Cron:** `vercel.json`-এ দিনে ১ বার `/api/worker` (`0 3 * * *` UTC) — শুধু পরিষ্কারের/শেষ-ভরসার জন্য।
3. **বাইরের scheduler (প্রস্তাবিত):** `chat-status-engine/.github/workflows/notification-worker.yml` প্রতি ৫ মিনিটে `/api/worker` ডাকে (GitHub শুধু **repo-র মূল** `.github/workflows/`-এর ফাইল চালায় — engine সাব-ফোল্ডারে রাখলে ফাইলটা মূল `.github/workflows/`-এ কপি করুন) (GitHub secrets: `CHAT_ENGINE_URL`, `CHAT_WORKER_SECRET`)। এটা best-effort; আমি এটা চালিয়ে পরীক্ষা করিনি। বিকল্প: cron-job.org।

যতক্ষণ এগুলোর একটা সত্যিই চালু করে নিজে পরীক্ষা না করছেন, "নোটিফিকেশন নিজে নিজে retry হয়" ধরে নেবেন না।

প্রতি retry: exponential backoff (৬০s, ১২০s, ২৪০s … সর্বোচ্চ ১ ঘণ্টা, `Retry-After` মানা হয়), সর্বোচ্চ ৮ বার, ৩ দিনের TTL, মেয়াদ শেষ হলে `expired`, ডিভাইস মৃত (404/410) হলে subscription বন্ধ, প্রতিটা চেষ্টার ইতিহাস `notification_attempts`-এ, এবং একটা কাজ একই সময়ে দুই worker পায় না।

---

## ৫. MongoDB-তে ডেটা কতদিন থাকে

| কালেকশন | কী | মেয়াদ |
|---|---|---|
| `user_presence` | last seen + প্রাইভেসি পতাকা | **স্থায়ী** (নিজে থেকে মোছা হয় না) |
| `message_receipts` | sent/delivered/seen | **স্থায়ী** (মোছার কোনো নিয়ম নেই; দরকার হলে হাতে) |
| `user_connections` | খোলা ট্যাব/ডিভাইস | মেয়াদ শেষের ১ ঘণ্টা পর auto-delete (TTL) |
| `event_deduplication` | replay ঠেকানোর key | token মেয়াদ + ১ ঘণ্টা (TTL) |
| `notification_queue` / `notification_attempts` | নোটিফিকেশন কাজ ও ইতিহাস | মেয়াদ + ৭ দিন (TTL + worker পরিষ্কার) |
| `device_subscriptions` | push subscription | মুছলে/মৃত হলে বন্ধ |
| `engine_metadata` | schema সংস্করণ | স্থায়ী |

---

## ৬. সমস্যা হলে

| লক্ষণ | কারণ / সমাধান |
|---|---|
| টিক সব ধূসর, online দেখা যায় না | `…/api/health` দেখুন। `config_valid:false` → Vercel env ঠিক করুন। `mongo_ok:false` → Atlas URI/পাসওয়ার্ড/Network Access। |
| ব্রাউজার কনসোলে CORS error | Vercel-এর `CHAT_STATUS_CORS_ORIGINS` = হুবহু `https://YOURNAME.pythonanywhere.com` (শেষে `/` বা path ছাড়া) |
| কনসোলে `Refused to connect` (CSP) | PythonAnywhere-এ `CHAT_STATUS_API_URL` সঠিক ও Reload হয়েছে কি দেখুন |
| `401 unauthorized` | দুই জায়গার JWT secret/ISSUER/AUDIENCE মেলেনি |
| PythonAnywhere error log-এ "switched OFF" | `.env`-এর `CHAT_STATUS_API_URL` (`https://` দিয়ে, path ছাড়া) বা secret (৩২+ অক্ষর) ঠিক করুন |
| সবকিছু আগের মতো কিন্তু Engine ছাড়া | স্বাভাবিক — fallback কাজ করছে |
| দুবার নোটিফিকেশন | `CHAT_PUSH_SENDER` ও Vercel-এর `CHAT_NOTIFICATION_ENABLED` একসাথে মিলিয়ে দেখুন (rust মোডে Python push বন্ধ থাকার কথা) |

**জরুরি ফেরত:** PythonAnywhere-এ `CHAT_STATUS_ENABLED=0` → Reload। সাথে সাথে Engine ছাড়া আগের অবস্থা।

---

## ৭. খরচ/সীমা সম্পর্কে অনুমান (নিজে যাচাই করুন)
একজন সক্রিয় ছাত্র প্রতি মিনিটে গড়ে প্রায় ৬–৭টা Engine রিকোয়েস্ট করে (heartbeat ৩ + presence ৩ + মাঝেমধ্যে receipt)। ৩০ জন × দিনে ২ ঘণ্টা ≈ মাসে ~৭ লাখ কল। Vercel Hobby-র মাসিক সীমা আপনার ড্যাশবোর্ডে দেখুন। কমাতে চাইলে `CHAT_STATUS_HEARTBEAT_SECONDS=40` ও `CHAT_STATUS_ONLINE_WINDOW_SECONDS=90` (এবং `CHAT_STATUS_CONNECTION_TTL_SECONDS=180`) দিন; PythonAnywhere-এ `CHAT_STATUS_HEARTBEAT_SECONDS=40`।

---

## ৮. লোকাল টেস্ট চালানো
`chat-status-engine/scripts/run_tests.sh` দেখুন (একটা MongoDB লাগে; `CHAT_TEST_MONGO_URI` দিন)। Unpredictable Class-এর টেস্ট: `python -m pytest tests -q` (জাভাস্ক্রিপ্ট DOM টেস্টের জন্য `npm install jsdom`)।

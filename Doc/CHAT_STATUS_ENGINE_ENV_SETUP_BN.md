# Chat Status Engine — সম্পূর্ণ Environment Setup Guide (বাংলা)

**Base ZIP:** `Math-class_phase2.zip`  
**এই গাইডের পরিধি:** শুধু Chat Status Engine-এর Vercel configuration, PythonAnywhere-এর Chat Status অংশ, MongoDB Atlas এবং GitHub Actions Worker। Math Class-এর অন্য `.env` settings এখানে অন্তর্ভুক্ত নয়।

> **গুরুত্বপূর্ণ:** এই গাইডের `YOUR_...` / `PASTE_...` মানগুলো নিজের আসল মান দিয়ে বদলাবে। আসল Secret কখনো GitHub-এ commit করবে না, ChatGPT-তে পাঠাবে না, Screenshot-এ দেখাবে না। `.env.example` হলো template; Production-এ Vercel Dashboard ও PythonAnywhere-এর আসল `.env`-এ মান বসাতে হবে।

---

## 1. আগে Architecture বুঝে নাও

- **PythonAnywhere:** বর্তমান Math Class Chat, SQLite message ও attachment storage আগের মতোই থাকবে। PythonAnywhere শুধু signed short-lived JWT তৈরি করে এবং Chat UI-কে Vercel Engine-এর URL দেয়।
- **Vercel:** Go Presence + Rust Receipts + ঐচ্ছিক Rust Chat Push/Retry চালায়। আলাদা Frontend লাগবে না।
- **MongoDB Atlas:** Presence, receipts, push subscriptions ও notification queue রাখে। Chat message বা attachment এখানে যাবে না।
- **GitHub Actions:** Worker-কে নির্দিষ্ট বিরতিতে ডেকে pending notification retry করতে সাহায্য করে। এটি নিজে Push পাঠায় না; Vercel-এর Worker endpoint-কে চালায়।

## 2. Secret তৈরি — একবারই তৈরি করবে

PythonAnywhere-এর Bash console-এ (অথবা নিজের নিরাপদ কম্পিউটারে) চালাও:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

যে দীর্ঘ random string তৈরি হবে সেটি কপি করে Password Manager/নিরাপদ জায়গায় রাখো। এটিই হবে `CHAT_STATUS_JWT_SECRET`। **একই মান Vercel এবং PythonAnywhere—দুই জায়গায় হুবহু বসবে।**

Worker-এর জন্য আরেকটি আলাদা Secret তৈরি করো:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

এটি হবে `CHAT_NOTIFICATION_WORKER_SECRET`। এই দ্বিতীয় Secret-টি Vercel-এর `CRON_SECRET` এবং GitHub-এর `CHAT_WORKER_SECRET`-এও একইভাবে বসবে। JWT Secret ও Worker Secret একে অপরের থেকে আলাদা রাখবে।

---

## 3. MongoDB Atlas থেকে URI সংগ্রহ

1. https://cloud.mongodb.com/ এ লগইন করো।
2. যে Atlas Project/Cluster ব্যবহার করবে সেটি খোলো।
3. **Database Access → Add New Database User**। আলাদা একটি user তৈরি করো; role `readWrite` এবং database scope `chat_status_engine` রাখো, যদি Atlas-এর UI-তে database-specific privilege নির্বাচন করা যায়।
4. শক্তিশালী password তৈরি করে নিরাপদে রাখো। Password-এ `@`, `:`, `/`, `?`, `#`, `%` ইত্যাদি special character থাকলে URI-তে দেওয়ার আগে percent-encode করতে হবে। সহজ উপায়: Atlas-generated password ব্যবহার করা।
5. **Network Access → Add IP Address**। Vercel-এর serverless IP স্থির নয়; এই সেটআপে সাধারণত `0.0.0.0/0` প্রয়োজন হয়। এটি network exposure বাড়ায়—তাই শক্তিশালী আলাদা DB password, সীমিত `readWrite` privilege এবং শুধু এই database-এ access দেবে। Atlas-এ IP allowlist-এর বিকল্প/paid network control থাকলে সেটি ব্যবহার করতে পারো।
6. **Database → Connect → Drivers** নির্বাচন করো; Driver হিসেবে Node.js/যেকোনো driver নির্বাচন করলেও connection string একই ধরনের হবে। `mongodb+srv://...` URI কপি করো।
7. `<password>` placeholder নিজের DB user password দিয়ে বদলাও। Database path হিসেবে `chat_status_engine` দাও। উদাহরণ:

```text
mongodb+srv://DB_USER:ENCODED_PASSWORD@cluster-name.xxxxx.mongodb.net/chat_status_engine?retryWrites=true&w=majority
```

এটি Vercel-এর `CHAT_STATUS_MONGODB_URI`-তে বসবে। URI কাউকে পাঠাবে না।

**Database name:** `chat_status_engine` — Vercel-এর `CHAT_STATUS_DATABASE_NAME`-এর মানও এটাই রাখবে। Collection হাতে তৈরি করার দরকার নেই; Engine প্রয়োজনমতো তৈরি করবে।

---

## 4. Vercel Dashboard — ঠিক কোন কোন Environment Variable বসবে

Vercel → তোমার আগের Chat Status Engine Project → **Settings → Environment Variables**। নতুন Project বানাবে না। Project-এর **Root Directory** হবে `chat-status-engine` (যদি Repository-র ভিতরে এই folder থাকে)। Framework Preset `Other`; Build Command/Install Command/Output Directory override কোরো না—ZIP-এর `vercel.json` ও Vercel detection ব্যবহার করো।

প্রতিটি Variable-এ **Production**, **Preview** ও **Development**—যে environment-এ deploy/test করবে সেটি নির্বাচন করো। Production অন্তত নির্বাচন করবে। Variable বদলালে নতুন Deployment করতে হবে; পুরোনো Deployment-এ নতুন মান নিজে থেকে প্রয়োগ হয় না।

### 4A. Core / Presence / Receipts — বাধ্যতামূলক

নিচের মানগুলো Vercel-এ বসাও:

```env
CHAT_STATUS_ENABLED=true
CHAT_STATUS_RECEIPTS_ENABLED=true
CHAT_STATUS_MONGODB_URI=mongodb+srv://DB_USER:ENCODED_PASSWORD@cluster-name.xxxxx.mongodb.net/chat_status_engine?retryWrites=true&w=majority
CHAT_STATUS_DATABASE_NAME=chat_status_engine
CHAT_STATUS_MONGODB_TIMEOUT_MS=5000

CHAT_STATUS_JWT_SECRET=PASTE_THE_SAME_JWT_SECRET_AS_PYTHONANYWHERE
CHAT_STATUS_ISSUER=arnab-math-class
CHAT_STATUS_AUDIENCE=chat-status-engine
CHAT_STATUS_TOKEN_TTL_SECONDS=300

CHAT_STATUS_CORS_ORIGINS=https://YOUR-MATH-CLASS-SUBDOMAIN.pythonanywhere.com
CHAT_STATUS_RATE_LIMIT=120
CHAT_STATUS_MAX_BODY_BYTES=65536

CHAT_STATUS_HEARTBEAT_SECONDS=20
CHAT_STATUS_ONLINE_WINDOW_SECONDS=45
CHAT_STATUS_CONNECTION_TTL_SECONDS=120
CHAT_STATUS_BATCH_SIZE=50
CHAT_STATUS_MAX_CONNECTIONS_PER_USER=10
```

**কোথা থেকে URL পাবে?** PythonAnywhere-এর Math Class website-এর আসল public URL। যেমন `https://yourusername.pythonanywhere.com`। শুধু origin বসাবে—শেষে `/`, কোনো page path, query string বা wildcard `*` নয়। Custom domain ব্যবহার করলে সেই exact `https://` origin দেবে।

**কোন মান দুই জায়গায় মিলবে?** `CHAT_STATUS_JWT_SECRET` অবশ্যই PythonAnywhere-এর একই variable-এর সঙ্গে byte-for-byte এক হতে হবে। `ISSUER` ও `AUDIENCE` দুই দিকেই একই রাখতে হবে; এই গাইডে দেওয়া default দুটোই ব্যবহার করো।

### 4B. Vercel Push Notification + Retry — তুমি Vercel-কে Chat Push Sender করতে চাইলে

যেহেতু তুমি Chat Notification Vercel/Rust থেকে পাঠাতে চাও, সব VAPID তথ্য ঠিকভাবে বসানোর পরই নিচের switch `true` করবে। শুধু `CHAT_NOTIFICATION_ENABLED=true` করলেই Push কাজ করবে না।

```env
CHAT_NOTIFICATION_ENABLED=true
CHAT_NOTIFICATION_RETRY_ENABLED=true
CHAT_NOTIFICATION_TTL_SECONDS=259200
CHAT_NOTIFICATION_MAX_ATTEMPTS=8
CHAT_NOTIFICATION_RETRY_BASE_DELAY_SECONDS=60
CHAT_NOTIFICATION_RETRY_MAX_DELAY_SECONDS=3600
CHAT_NOTIFICATION_BATCH_SIZE=25
CHAT_NOTIFICATION_RETENTION_SECONDS=604800
CHAT_NOTIFICATION_SEND_TIMEOUT_SECONDS=8

CHAT_NOTIFICATION_WORKER_SECRET=PASTE_THE_WORKER_SECRET_CREATED_ABOVE
CRON_SECRET=PASTE_THE_EXACT_SAME_WORKER_SECRET

CHAT_VAPID_PUBLIC_KEY=PASTE_MATCHING_VAPID_PUBLIC_KEY
CHAT_VAPID_PRIVATE_KEY=PASTE_RAW_BASE64URL_PRIVATE_KEY
CHAT_VAPID_CLAIMS_EMAIL=your-verified-email@example.com
```

`CHAT_NOTIFICATION_WORKER_SECRET` এবং `CRON_SECRET`-এ একই Worker Secret বসবে। এটি `CHAT_STATUS_JWT_SECRET` থেকে আলাদা হবে।

### 4C. VAPID Key কোথা থেকে পাবে — খুব গুরুত্বপূর্ণ

Push Subscription যে VAPID Public Key দিয়ে তৈরি হয়েছিল, Push পাঠানোর সময়ও সেই একই key pair ব্যবহার করতে হবে। তাই নতুন VAPID key pair বানাবে না। PythonAnywhere-এর বর্তমান Math Class `.env`-এ আগে থেকেই থাকা এই তিনটি variable ব্যবহার করবে:

- `VAPID_PUBLIC_KEY`
- `VAPID_PRIVATE_KEY`
- `VAPID_CLAIMS_EMAIL`

এগুলো **PythonAnywhere-তে নতুন করে বসানোর Chat Status variables নয়**; পুরোনো Push System-এর বিদ্যমান মান। এগুলো মুছবে বা বদলাবে না।

#### Private Key-কে Rust/Vercel format-এ রূপান্তর

1. PythonAnywhere-র Bash console খোলো।
2. Math Class project-এর `chat-status-engine` folder-এ যাও। উদাহরণ:

```bash
cd ~/YOUR_REPOSITORY_FOLDER/chat-status-engine
```

3. Script-এর dependency `cryptography` না থাকলে তোমার Math Class virtualenv সক্রিয় করে `pip install cryptography` করো। Production app-এর requirements অকারণে পরিবর্তন করার দরকার নেই; script চালানোর environment-এ package থাকতে হবে।
4. PythonAnywhere `.env` থেকে বর্তমান `VAPID_PRIVATE_KEY` value নিরাপদে কপি করো। তারপর চালাও:

```bash
python scripts/vapid_key_to_raw.py 'yqPSNEFX6FsoThsYcOE5Ulp0Dk_hfAp_wKZY8SMoAHU'
```

5. Script দুইটি output দেবে:

```text
CHAT_VAPID_PRIVATE_KEY=...
CHAT_VAPID_PUBLIC_KEY=...
```

6. প্রথম output-এর মান Vercel `CHAT_VAPID_PRIVATE_KEY`-তে বসাও। দ্বিতীয় output-এর মান Vercel `CHAT_VAPID_PUBLIC_KEY`-তে বসাও। Script-এর generated public key এবং PythonAnywhere-র `VAPID_PUBLIC_KEY` একই key pair-এর হতে হবে।
7. `CHAT_VAPID_CLAIMS_EMAIL`-এ PythonAnywhere-র `VAPID_CLAIMS_EMAIL`-এর একই email দাও। `mailto:` prefix থাকলে বাদ দিয়ে শুধু email দিলেও Rust config সেটি গ্রহণ করে।

**সতর্কতা:** Script-এর output-এ Private Key থাকবে। এটি Screenshot, GitHub, chat বা public log-এ দেবে না। Vercel Dashboard-এ Secret হিসেবে বসাও।

### 4D. Notification Worker

Vercel-এর `CHAT_NOTIFICATION_WORKER_SECRET` ও `CRON_SECRET` এক হওয়া জরুরি। Vercel Cron-এর জন্য `CRON_SECRET` ব্যবহার হয়। GitHub Actions-ও একই Secret ব্যবহার করবে (নিচের Section 6)।

---

## 5. PythonAnywhere — শুধু Chat Status Engine-এর `.env` অংশ

PythonAnywhere → Files → Math Class project-এর root `.env` খুলে **শুধু নিচের Chat Status অংশটি** রাখো/আপডেট করো। Math Class-এর অন্য `.env` variable এই গাইডে বদলানোর দরকার নেই।

```env
# Chat Status Engine — PythonAnywhere only
CHAT_STATUS_ENABLED=1
CHAT_STATUS_API_URL=https://YOUR-VERCEL-PROJECT.vercel.app
CHAT_STATUS_JWT_SECRET=PASTE_THE_EXACT_SAME_JWT_SECRET_AS_VERCEL

CHAT_STATUS_ISSUER=arnab-math-class
CHAT_STATUS_AUDIENCE=chat-status-engine
CHAT_STATUS_TOKEN_TTL_SECONDS=300
CHAT_STATUS_HEARTBEAT_SECONDS=20
CHAT_STATUS_ONLINE_WINDOW_SECONDS=45
CHAT_STATUS_RECEIPT_POLL_SECONDS=6
CHAT_STATUS_REQUEST_TIMEOUT_SECONDS=8

# Hand ONLY chat-message phone push to Vercel/Rust
CHAT_PUSH_SENDER=rust
```

**কোথা থেকে URL পাবে?** Vercel Project → Deployments → সর্বশেষ সফল Production Deployment → Visit/Domain। শুধু root URL বসাবে, যেমন `https://your-project.vercel.app`; `/api/health` বা অন্য path যোগ করবে না।

**PythonAnywhere-তে Vercel-এর এই variable-গুলো বসাবে না:** MongoDB URI, `CHAT_NOTIFICATION_WORKER_SECRET`, `CRON_SECRET`, `CHAT_VAPID_PRIVATE_KEY` বা `CHAT_VAPID_PUBLIC_KEY`। এগুলো Vercel-এ থাকবে। PythonAnywhere-র পুরোনো `VAPID_*` keys আগের Push System-এর জন্য যেমন আছে তেমনই থাকবে; সেগুলোই Rust-এর key conversion-এর source।

`.env` Save করার পর PythonAnywhere → **Web → Reload** করো। Error log-এ `Chat Status Engine ... switched OFF` বা configuration warning আছে কি না দেখো।

> `CHAT_PUSH_SENDER=rust` দিলে Chat message-এর phone push Python sender থেকে Vercel/Rust-এ hand over হয়। Vercel Push কাজ না করলে Python Push স্বয়ংক্রিয়ভাবে fallback হবে—এমন নিশ্চয়তা এই implementation দেয় না। তাই Push test ব্যর্থ হলে সাময়িকভাবে `CHAT_PUSH_SENDER=python` করে Web Reload করলে পুরোনো Chat Push sender-এ ফিরে যাবে।

---

## 6. GitHub Actions Worker — Secret ও Workflow

ZIP-এ workflow আছে:

`chat-status-engine/.github/workflows/notification-worker.yml`

GitHub Actions কেবল Repository-র root `.github/workflows/` folder-এর workflow চালায়। তাই এই file-টি Repository-র root-এ কপি করতে হবে:

`YOUR_REPOSITORY/.github/workflows/notification-worker.yml`

GitHub → Repository → **Settings → Secrets and variables → Actions → New repository secret**। নিচের দুইটি Secret তৈরি করো:

| GitHub Secret Name | Value কোথা থেকে পাবে |
|---|---|
| `CHAT_ENGINE_URL` | Vercel Production URL, যেমন `https://your-project.vercel.app` — `/api` path নয় |
| `CHAT_WORKER_SECRET` | Vercel-এর `CHAT_NOTIFICATION_WORKER_SECRET`-এর হুবহু একই মান |

তারপর GitHub → Actions → `chat-notification-worker` workflow → **Run workflow** দিয়ে হাতে একবার চালিয়ে দেখো। `2xx` status এবং JSON summary আসা উচিত। `401/403` হলে Worker Secret মেলেনি। `inactive` হলে Vercel-এ `CHAT_NOTIFICATION_ENABLED` সত্যিই `true` কি না এবং নতুন Deployment হয়েছে কি না দেখো।

GitHub Schedule best-effort; ৫ মিনিটের schedule মানে ঠিক প্রতি ৫ মিনিটে execution নিশ্চিত নয়। GitHub Actions Worker real-time Push-এর বিকল্প নয়—এটি queue retry-তে সাহায্য করে।

---

## 7. Deploy ও Health Check-এর সঠিক ক্রম

1. MongoDB Atlas DB user, password ও Network Access প্রস্তুত করো।
2. JWT Secret ও Worker Secret তৈরি করো।
3. Vercel-এ Section 4-এর সব variable বসাও। Notification চালু করতে চাইলে VAPID তিনটি মানও আগে বসাও।
4. Vercel Project Root Directory `chat-status-engine` নিশ্চিত করো। Framework `Other`; Build Command, Install Command ও Output Directory override কোরো না।
5. **Redeploy** করো। Environment Variable পরিবর্তনের পর নতুন deployment আবশ্যক।
6. এই URL পরীক্ষা করো:

```text
https://YOUR-VERCEL-PROJECT.vercel.app/api/health
https://YOUR-VERCEL-PROJECT.vercel.app/api/health/rust
```

Core Health-এ `mongo_ok: true` এবং `config_valid: true` প্রত্যাশিত। Rust Health-এও MongoDB/config সফল হওয়া দরকার। Health endpoint সচল মানে Notification endpoint-ও সচল—এমন নয়।

7. PythonAnywhere `.env`-এ Section 5-এর Chat Status settings বসিয়ে Web Reload করো।
8. দুইটি Student Account দিয়ে Presence/Receipts পরীক্ষা করো।
9. Push test করার আগে নিশ্চিত হও: Browser/Android-এ Notification permission granted, device subscription তৈরি হয়েছে, subscription Vercel-এর `device_subscriptions` collection-এ সংরক্ষিত, VAPID key pair মেলে, এবং Rust subscription/notification endpoint সফল response দিচ্ছে।
10. GitHub Actions workflow হাতে Run করো; Worker response পরীক্ষা করো।

---

## 8. Notification না এলে কোন জায়গায় কী দেখবে

| লক্ষণ | কোথায় পরীক্ষা করবে |
|---|---|
| `/api/health` ভালো, কিন্তু Push নেই | Health endpoint Push Delivery যাচাই করে না; Vercel Runtime Logs দেখো |
| `/api/notifications/subscription` এ 404 | Vercel rewrite/API route mapping এবং Rust handler path পরীক্ষা করো; `.env` বদলে এটি ঠিক হবে না |
| 401/403 | JWT Secret (Engine API) অথবা Worker Secret (Worker API) mismatch |
| 400/config error | VAPID public/private pair, claims email, request body ও subscription keys |
| Subscription collection-এ device নেই | Browser permission, frontend subscribe request, public VAPID key ও subscription endpoint |
| Push provider 404/410 | Subscription endpoint expired/invalid; device-কে নতুন করে subscribe করতে হবে |
| Worker inactive | `CHAT_NOTIFICATION_ENABLED=true` না থাকা, Vercel-এ নতুন deployment না হওয়া, অথবা worker config disabled |
| GitHub workflow 401/403 | `CHAT_WORKER_SECRET` অবশ্যই Vercel `CHAT_NOTIFICATION_WORKER_SECRET`-এর সমান হতে হবে |

**এই Phase 2 ZIP-এর গুরুত্বপূর্ণ Code-level সতর্কতা:** `chat-status-engine/vercel.json`-এ notification rewrite source `/api/notifications/:path*` হলেও destination `/api/rust/notifications`-এ wildcard suffix স্পষ্টভাবে forward করা হয়নি। তাই `/subscription`, `/enqueue` ইত্যাদি sub-path Vercel Logs-এ পরীক্ষা করো। কোনো endpoint 404 দিলে সেটি Environment Variable দিয়ে সমাধান হবে না; `vercel.json` routing এবং Rust handler-এর path handling code fix করতে হবে। একইভাবে Health Check pass করলেই notification route pass হয়েছে ধরে নেবে না।

---

## 9. নিরাপদে পুরোনো Push-এ ফিরে যাওয়া

Vercel/Rust Push কাজ না করলে PythonAnywhere `.env`-এ শুধু:

```env
CHAT_PUSH_SENDER=python
```

করে Web → Reload করো। এতে chat-message phone push পুরোনো Python sender-এ ফিরে যাবে। Chat Status Presence/Receipts চালু রাখতে চাইলে `CHAT_STATUS_ENABLED=1` রাখা যায়। পুরো Status Engine বন্ধ করতে চাইলে:

```env
CHAT_STATUS_ENABLED=0
CHAT_PUSH_SENDER=python
```

তারপর Web Reload করো। SQLite message ও attachment storage এই পরিবর্তনে স্থানান্তর বা মুছে যায় না।

---

## 10. Final Checklist

- [ ] Vercel-এ `CHAT_STATUS_ENABLED=true`
- [ ] Vercel MongoDB URI সঠিক এবং Atlas Network Access configured
- [ ] Vercel ও PythonAnywhere `CHAT_STATUS_JWT_SECRET` হুবহু একই
- [ ] Vercel/PythonAnywhere Issuer ও Audience একই
- [ ] Vercel CORS origin-এ Math Class-এর exact HTTPS origin আছে
- [ ] Vercel-এ VAPID Public Key, matching Raw Private Key ও Claims Email আছে
- [ ] Vercel `CHAT_NOTIFICATION_ENABLED=true`
- [ ] PythonAnywhere `CHAT_STATUS_ENABLED=1`
- [ ] PythonAnywhere `CHAT_STATUS_API_URL` সঠিক Vercel origin
- [ ] PythonAnywhere `CHAT_PUSH_SENDER=rust`
- [ ] PythonAnywhere Web App Reload হয়েছে
- [ ] Browser Notification permission granted এবং subscription তৈরি হয়েছে
- [ ] MongoDB `device_subscriptions`-এ subscription আছে
- [ ] GitHub root `.github/workflows/notification-worker.yml` আছে
- [ ] GitHub `CHAT_ENGINE_URL` ও `CHAT_WORKER_SECRET` secrets সেট করা
- [ ] GitHub workflow manual run সফল
- [ ] Notification sub-routes Vercel Logs-এ 2xx response দিচ্ছে

**Deploy-ready ঘোষণা করার আগে বাস্তব Android/Chrome device-এ Push পাঠিয়ে পরীক্ষা করতে হবে। Health Check একা যথেষ্ট নয়।**

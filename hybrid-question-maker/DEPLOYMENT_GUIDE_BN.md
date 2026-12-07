# Hybrid Question Maker — সম্পূর্ণ ডিপ্লয়মেন্ট গাইড (বাংলা)

> এই গাইডটি Phase 3 অনুযায়ী লেখা। পুরনো Cloudflare Pages নির্দেশনা বাদ দেওয়া হয়েছে।
> **শেষে "পরীক্ষা করা হয়েছে কী" অংশ দেখুন:** Render, MongoDB Atlas আর বাস্তব AI সার্ভিসে আমি নিজে ডিপ্লয় করে দেখতে পারিনি। নিচের ধাপগুলো কোড ও ডকুমেন্টেশন থেকে তৈরি, তাই প্রথমবার কোনো ছোট সমস্যা হলে "সাধারণ সমস্যা ও সমাধান" অংশ দেখুন।

---

## ১. পুরো ছবিটা এক নজরে

```
টিচার (ব্রাউজার)
   │ ১) Math Class-এ লগইন (একবারই)
   ▼
Math Class — PythonAnywhere Free  ──(সই করা ৬০ সেকেন্ডের টোকেন)──►  Hybrid Frontend (Render Static Site)
   ▲  ▲                                                                        │
   │  └── "Hybrid Question Bank" পেজ (আপনার Math Class-এর ভেতরেই)                │ API কল
   │         │ ব্রাউজার সরাসরি Hybrid API-কে ডাকে                                  ▼
   │         └─────────────────────────────────────────────────────►  Hybrid Backend (Render Docker)
   │                                                                              │  শুধু এই ব্যাকএন্ড
   └─ নির্বাচিত প্রশ্ন "My Questions" ও আপনার Draft টেস্টে যোগ হয়               ▼
                                                                          MongoDB Atlas (Free M0)
```

**মনে রাখার তিনটি নিয়ম**

1. **MongoDB-তে শুধু Render-এর Hybrid ব্যাকএন্ড যুক্ত হয়।** PythonAnywhere **Free** প্ল্যানে ডাটাবেস সংযোগ (MongoDB) খোলা যায় না। এটা PythonAnywhere-এর সীমা, তাই Math Class সরাসরি Atlas-এ যায় না। এর বদলে আপনার ব্রাউজার Hybrid API-র সাথে কথা বলে। ফলে Math Class-এ কোনো MongoDB পাসওয়ার্ড বা AI key থাকে না।
2. **AI কখনো ছবি বা PDF পায় না।** শুধু বের করা টেক্সট যায়।
3. **সব নিয়ন্ত্রণ Math Class-এর টিচার সাইডে:** প্রশ্ন দেখা, এডিট, মোছা, ছবি যোগ, বাছাই, টেস্টে যোগ করা — সবই "Hybrid Question Bank" পেজ থেকে।

---

## ২. আগে যা যা লাগবে (সবই ফ্রি)

| জিনিস | কোথা থেকে |
|---|---|
| GitHub রিপোজিটরি (Math Class + `hybrid-question-maker/`) | আপনার আছে |
| Render অ্যাকাউন্ট ও একটি Project | আপনার আছে (নতুন Project বানাবেন না) |
| MongoDB Atlas অ্যাকাউন্ট (Free M0) | atlas.mongodb.com |
| PythonAnywhere Free অ্যাকাউন্ট (Math Class) | আপনার আছে |
| AI API key (ফ্রি কোটা) | নিচে ধাপ ৬ |

নিজের জন্য গোপন কোড বানিয়ে নিন (তিনটি আলাদা কোড লাগবে। প্রতিটি আলাদা মান):

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

এটা তিনবার চালান এবং আলাদা জায়গায় লিখে রাখুন (কোথাও GitHub-এ তুলবেন না):

- `HYBRID_SECRET_KEY`
- `INTERNAL_API_SECRET`
- `HYBRID_SSO_SECRET` ← **Math Class-এও ঠিক একই মান বসবে**

---

## ৩. MongoDB Atlas সেটআপ

1. Atlas-এ লগইন → **Create** → **M0 (Free)** ক্লাস্টার তৈরি করুন (Region: Render-এর যে Region নেবেন তার কাছাকাছি, যেমন Singapore)।
2. **Database Access** → Add New Database User → একটি username ও শক্তিশালী পাসওয়ার্ড দিন (Role: *Read and write to any database* যথেষ্ট)।
3. **Network Access** → আপনি জানিয়েছেন প্রয়োজনীয় অ্যাক্সেস আগেই খোলা আছে। না থাকলে Render ফ্রি প্ল্যানের IP পরিবর্তনশীল, তাই সাধারণত `0.0.0.0/0` (সবখান থেকে) দিতে হয়। সেক্ষেত্রে ডাটাবেস ইউজারের পাসওয়ার্ড অবশ্যই শক্তিশালী রাখুন।
4. **Connect → Drivers** থেকে URI কপি করুন। দেখতে এমন:
   `mongodb+srv://USERNAME:PASSWORD@cluster0.xxxxx.mongodb.net/?retryWrites=true&w=majority`
   - `< >` চিহ্ন সরিয়ে আসল পাসওয়ার্ড বসান।
   - পাসওয়ার্ডে বিশেষ চিহ্ন থাকলে এনকোড করুন: `@`→`%40`, `:`→`%3A`, `/`→`%2F`, `?`→`%3F`, `#`→`%23`, `%`→`%25`।
5. ডাটাবেসের নাম: `hybrid_question_maker` (অবশ্যই `hybrid` দিয়ে শুরু)। আপনাকে হাতে কিছু বানাতে হবে না। ব্যাকএন্ড প্রথমবার চালু হলে নিজেই `hqm_*` কালেকশন ও ইনডেক্স বানায়।

> এই URI **শুধু Render-এ** বসবে। Math Class-এর `.env`-এ **বসাবেন না**।

**কালেকশনগুলো (সবই `hqm_` দিয়ে শুরু):** `hqm_jobs`, `hqm_meta`, `hqm_question_sets`, `hqm_questions` (ডুপ্লিকেট প্রতিরোধের ইউনিক ইনডেক্স সহ), `hqm_sso_nonces` (এক-বার-ব্যবহারযোগ্য টোকেন, নিজে থেকে মুছে যায়)। Math Class-এর `mc_*` কালেকশন লাগে না, কারণ Math Class MongoDB ব্যবহার করে না। প্রশ্ন টেস্টে নেওয়া হলে সেগুলো Math Class-এর নিজস্ব SQLite টেবিলেই (`bank_questions`, `questions`) যায়।

---

## ৪. Render — একই Project-এ দুটি সার্ভিস

আপনার Project-এ ইতিমধ্যে Docker Web Service (ব্যাকএন্ড) আছে। এখন একই Project-এ একটি **Static Site** যোগ হবে।

### ৪.ক Docker ব্যাকএন্ড (আগে থেকে থাকা সার্ভিস)

Dashboard → আপনার সার্ভিস → **Environment** → নিচের ভেরিয়েবলগুলো বসান।
(আমাদের `render.yaml` ফাইলেও সব আছে — ৪.গ দেখুন।)

| Key | মান |
|---|---|
| `HYBRID_ENV` | `production` |
| `HYBRID_MONGODB_URI` | ধাপ ৩-এর URI |
| `HYBRID_DATABASE_NAME` | `hybrid_question_maker` |
| `HYBRID_SECRET_KEY` | ধাপ ২-এর প্রথম কোড |
| `INTERNAL_API_SECRET` | ধাপ ২-এর দ্বিতীয় কোড |
| `HYBRID_SSO_SECRET` | ধাপ ২-এর তৃতীয় কোড (Math Class-এও একই) |
| `HYBRID_ALLOWED_ORIGINS` | `https://আপনার-static-site.onrender.com,https://আপনার-নাম.pythonanywhere.com` (দুটোই লাগবে; শেষে `/` বা পাথ নয়) |
| `HYBRID_WORK_DIR` | `/data/work` |
| `HYBRID_MAX_JOBS` | `1` |
| `HYBRID_PAGE_WORKERS` | `1` |
| `HYBRID_MAX_UPLOAD_MB` / `HYBRID_MAX_TOTAL_UPLOAD_MB` / `HYBRID_MAX_FILES` | `15` / `30` / `8` |
| AI ভেরিয়েবল | ধাপ ৬ |

Health Check Path: `/api/v1/health`।

### ৪.খ Static Site (ফ্রন্টএন্ড)

Dashboard → **New → Static Site** → একই GitHub রিপো → **একই Project** নির্বাচন করুন:

| ঘর | মান |
|---|---|
| Root Directory | `hybrid-question-maker/frontend` |
| Build Command | `npm ci && npm run build` |
| Publish Directory | `dist` |
| Environment | `NODE_VERSION` = `22` |
| Environment | `VITE_API_BASE_URL` = ব্যাকএন্ডের পাবলিক URL (যেমন `https://hybrid-question-maker-api.onrender.com`) |
| Environment | `VITE_MATH_CLASS_URL` = আপনার Math Class URL (যেমন `https://আপনার-নাম.pythonanywhere.com`) |

**Headers** (Settings → Headers) — নিরাপত্তার জন্য যোগ করুন (Blueprint ব্যবহার করলে `render.yaml` নিজেই দেয়):

- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: no-referrer`
- `X-Frame-Options: DENY`
- `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data: https://res.cloudinary.com; connect-src 'self' https://আপনার-ব্যাকএন্ড.onrender.com; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`

> `connect-src`-এ ঠিক ব্যাকএন্ডের URL দিন, কারণ ফ্রন্টএন্ড শুধু সেখানেই কল করতে পারবে। `frame-ancestors 'none'` আছে কারণ আমরা iframe নয়, **একই ট্যাবে রিডাইরেক্ট** ব্যবহার করি (থার্ড-পার্টি কুকির ওপরও নির্ভর করি না)।

### ৪.গ Blueprint (চাইলে এক ধাপে)

রিপোর রুটে `render.yaml` আছে (দুটো সার্ভিসই লেখা)। ব্যবহার করতে: Dashboard → **New → Blueprint** → রিপো বাছুন।
**সতর্কতা:** আপনার বিদ্যমান Docker সার্ভিসের নাম আর `render.yaml`-এর প্রথম সার্ভিসের `name` মিলতে হবে। না মিললে Render দ্বিতীয় ব্যাকএন্ড বানাতে পারে। মিলিয়ে নিন বা Static Site আলাদাভাবে (৪.খ) যোগ করুন।

### ৪.ঘ Render Free-এর বাস্তব সীমা (জেনে রাখুন)

- ১৫ মিনিট কাজ না থাকলে ব্যাকএন্ড **ঘুমিয়ে যায়**। পরের প্রথম অনুরোধে জাগতে প্রায় ১ মিনিট লাগতে পারে।
- RAM ৫১২ MB। একসাথে একটি OCR কাজ (`HYBRID_MAX_JOBS=1`)। বড়/অনেক পেজের PDF ধীর হবে বা মেমরি শেষ হতে পারে। তাই ফাইলের আকার ও সংখ্যার সীমা কমানো আছে।
- ফ্রি প্ল্যানে স্থায়ী ডিস্ক নেই: রিস্টার্টে `/data/work`-এর অস্থায়ী ফাইল মুছে যায়। তৈরি হওয়া প্রশ্ন **MongoDB-তে থাকে**, তাই হারায় না। শুধু চলতে থাকা কাজ থেমে যেতে পারে (আবার আপলোড করুন)।
- বড় কাজের জন্য পেইড প্ল্যান লাগলে আমি নিজে কিছু বদলাইনি। সিদ্ধান্ত আপনার।

---

## ৫. PythonAnywhere (Math Class)

Math Class-এর URL ও কোড অপরিবর্তিত থাকে। শুধু `.env`-এ চারটি লাইন যোগ হয় (পাথ: `~/আপনার-রিপো/.env`):

```
HYBRID_FRONTEND_URL=https://আপনার-static-site.onrender.com
HYBRID_API_URL=https://আপনার-ব্যাকএন্ড.onrender.com
HYBRID_SSO_SECRET=<ধাপ ২-এর তৃতীয় কোড — Render-এর সাথে হুবহু এক>
```

`HYBRID_SSO_ISSUER`, `HYBRID_SSO_AUDIENCE`, `HYBRID_TEACHER_ID` ডিফল্টেই ঠিক আছে (বদলালে দুই পাশেই মেলাতে হবে)।

তারপর Web ট্যাব → **Reload**। এই চারটি না বসালে ফিচার বন্ধ থাকে (Math Class আগের মতোই চলে)। `pymongo` ইনস্টল করার দরকার নেই।

নতুন কিছু ইনস্টল না করেই চলে। পুরনো `add_questions.html` নামের অব্যবহৃত টেমপ্লেট ফাইলটি মুছে ফেলা হয়েছে।

---

## ৬. AI সেটআপ — একাধিক key, একাধিক প্রোভাইডার, ফ্রি কোটা

### কীভাবে কাজ করে

প্রতিটি প্রোভাইডারে ১ থেকে ১০টি পর্যন্ত key রাখা যায় (`GEMINI_API_KEY_1`, `_2`, `_3` …)।

1. সবসময় আগে **Key 1** ব্যবহার হয়।
2. Key 1-এর কোটা শেষ বা rate limit (HTTP 429) হলে **Key 2**, তারপর **Key 3**।
3. একই প্রোভাইডারের সব key ব্যবহারের অযোগ্য হলে `AI_FALLBACK_PROVIDERS`-এর ক্রমে **পরের প্রোভাইডার**।
4. কোটা-শেষ key কিছুক্ষণ বিশ্রামে যায় (প্রথমে প্রায় ৬৫ সেকেন্ড, বারবার হলে বাড়ে)। বাতিল/ভুল key ২৪ ঘণ্টা বন্ধ থাকে, আর key বদলালে নতুন করে শুরু হয়।
5. ভুল ইনপুট, সার্ভার ডাউন বা টাইমআউট হলে key ঘোরানো হয় না। অকারণে কোটা নষ্ট হয় না। মোট চেষ্টাও সীমিত, অসীম লুপ নেই।
6. কোন প্রোভাইডারের কোন slot ব্যবহার হয়েছে তা কাজের ফলাফলে (`key_slots_used`) থাকে। key নিজে কখনো লগে বা API-তে আসে না।
7. সব AI বন্ধ হলেও **"local"** অফলাইন মোড কাজ করে: যেসব প্রশ্নে আগে থেকেই অপশন আছে সেগুলো হুবহু বের করে (কিছু বানায় না, উত্তর না থাকলে খালি রাখে, নিশ্চিত নয় বলে চিহ্নিত করে)।

### ফ্রি Gemini (প্রস্তাবিত শুরু)

1. aistudio.google.com → **Get API key**।
2. **গুরুত্বপূর্ণ:** ২০২৬-এ Google-এর ফ্রি কোটা **প্রজেক্ট ধরে** গোনা হয়, key ধরে নয়। একই প্রজেক্টের তিনটি key একই কোটা ভাগ করে। তাই প্রতিটি key **আলাদা Google Cloud প্রজেক্টে** বানান, নইলে Key 2/Key 3 কোনো বাড়তি কোটা দেবে না।
3. ফ্রি ধাপে পাঠানো লেখা Google তাদের মডেল উন্নত করতে ব্যবহার করতে পারে। অর্থাৎ পরীক্ষার প্রশ্ন বাইরে যাবে এটা মেনে নিলে ব্যবহার করুন।
4. পুরনো মডেল `gemini-2.0-flash` ২০২৬-এর ১ জুনে বন্ধ হয়েছে। তাই ডিফল্ট `gemini-flash-lite-latest` (সবচেয়ে নতুন Flash-Lite-কে অনুসরণ করে) রাখা হয়েছে। **এই নামটা আমি বাস্তব API-তে পরীক্ষা করিনি।** কাজ না করলে (লগে/কাজের ত্রুটিতে "does not know this model" আসবে) AI Studio থেকে বর্তমান ফ্রি মডেলের নাম দেখে `AI_GEMINI_DEFAULT_MODEL` এবং `AI_GEMINI_MODELS` দিন।
5. ফ্রি লিমিট ছোট (প্রতি মিনিটে ও প্রতিদিন নির্দিষ্ট অনুরোধ), তাই একসাথে অনেক পেজ দিলে ধীর হবে বা কোটা শেষ হবে। প্রতিটি আপলোডে সর্বোচ্চ `AI_MAX_MCQ_CHUNKS` (ডিফল্ট ১২) টি AI অনুরোধ হয়।

Render-এ:

```
AI_PROVIDER=gemini
AI_FALLBACK_PROVIDERS=compat,local
GEMINI_API_KEY_1=...   (প্রজেক্ট ১)
GEMINI_API_KEY_2=...   (প্রজেক্ট ২)
GEMINI_API_KEY_3=...   (প্রজেক্ট ৩)
```

### অন্য ফ্রি প্রোভাইডার (OpenAI-সামঞ্জস্যপূর্ণ — "compat")

Groq বা OpenRouter-এর `:free` মডেল ইত্যাদি। প্রোভাইডারের বর্তমান শর্ত নিজে দেখে নিন:

```
AI_COMPAT_BASE_URL=https://<প্রোভাইডারের-api-ঠিকানা>/v1
AI_COMPAT_MODELS=<মডেলের-নাম>
COMPAT_API_KEY_1=...
COMPAT_API_KEY_2=...
```

### OpenAI / Anthropic — সাবধান

এদের **ফ্রি API ধাপ নেই** — ব্যবহার করলে টাকা কাটে। আমরা এদের key ডিফল্টে খালি রেখেছি এবং `AI_FALLBACK_PROVIDERS`-এ রাখিনি, তাই নিজে থেকে কখনো ব্যবহার হবে না। জেনেশুনে ব্যবহার করতে চাইলে key বসান এবং ক্রমে নাম যোগ করুন (যেমন `AI_FALLBACK_PROVIDERS=compat,openai,local`)। এদের ডিফল্ট মডেলের নামও বর্তমান আছে কি না আপনাকে যাচাই করতে হবে।

কোনো প্রোভাইডারের ফ্রি কোটা চিরকাল থাকবে এমন ধরে নেওয়া হয়নি। কোটা শেষ হলে বা বিলিং চাইলে ওপরের নিয়মে পরের key/প্রোভাইডারে যায়, আর কিছু না পেলে স্পষ্ট ত্রুটি দেখায়।

---

## ৭. টিচার সাইন-ইন (SSO) কীভাবে কাজ করে

1. আপনি Math Class-এ লগইন করেন (বিদ্যমান ব্যবস্থা)।
2. Dashboard-এর **Hybrid Question Maker** বাটনে চাপ দিলে Math Class একটি **সই করা টোকেন** বানায়: ৬০ সেকেন্ড মেয়াদ, **একবার** ব্যবহারযোগ্য, issuer ও audience সহ।
3. ব্রাউজার একই ট্যাবে Hybrid ফ্রন্টএন্ডে যায়। টোকেন ঠিকানার `#` অংশে থাকে (কোনো সার্ভারের লগে যায় না)। ফ্রন্টএন্ড সঙ্গে সঙ্গে ঠিকানা থেকে মুছে ফেলে।
4. Hybrid ব্যাকএন্ড সই, issuer, audience, মেয়াদ ও একবার-ব্যবহার যাচাই করে একটি স্বল্পমেয়াদী সেশন দেয় (ডিফল্ট ২ ঘণ্টা, সর্বোচ্চ ১২ ঘণ্টা)। আর পাসওয়ার্ড লাগে না।
5. মেয়াদোত্তীর্ণ, নকল বা পুনর্ব্যবহৃত টোকেন বাতিল হয়।

**একটি সিদ্ধান্ত যা ব্রিফ থেকে আলাদা:** ব্রিফে "secure session cookies" লেখা ছিল। কিন্তু ফ্রন্টএন্ড ও ব্যাকএন্ড দুটোই `onrender.com`-এর আলাদা সাবডোমেইন (cross-site), আর ব্রাউজাররা থার্ড-পার্টি কুকি ক্রমশ আটকাচ্ছে। তাই সেশন একটি স্বল্পমেয়াদী signed টোকেন, যা ট্যাবের `sessionStorage`-এ থাকে (ট্যাব বন্ধ হলে চলে যায়)। কঠোর CSP থাকায় (শুধু নিজের স্ক্রিপ্ট চলে) XSS ঝুঁকি কমানো আছে। কাস্টম ডোমেইন নিলে ভবিষ্যতে কুকিতে যাওয়া যাবে।

**দুই পাশে মেলাতে হবে:** `HYBRID_SSO_SECRET` (হুবহু), `HYBRID_SSO_ISSUER`, `HYBRID_SSO_AUDIENCE`।

---

## ৮. ডিপ্লয়ের পর স্বাস্থ্য পরীক্ষা

ব্রাউজারে বা টার্মিনালে (প্রথমবার ঘুম ভাঙতে সময় লাগতে পারে):

```bash
curl https://আপনার-ব্যাকএন্ড.onrender.com/api/v1/health         # {"ok":true,...,"status":"ok"}
curl https://আপনার-ব্যাকএন্ড.onrender.com/api/v1/health/ready   # MongoDB ও ইঞ্জিন প্রস্তুত কি না
```

`health/ready`-এ ব্যর্থ হলে: MongoDB URI, Atlas Network Access, বা ইঞ্জিন (ocr, mcq-engine ইত্যাদি) সমস্যা — বার্তায় কারণ লেখা থাকে। Docker বিল্ডের সময় `verify-install.sh` নিজে পরীক্ষা করে সব ইঞ্জিন, OCR ভাষা (`ben`, `eng`, `osd`) আর লাইব্রেরি আছে কি না। না থাকলে বিল্ডই ব্যর্থ হয়।

---

## ৯. আপলোড ও প্রশ্নব্যাংক পরীক্ষা (ধাপে ধাপে)

1. Math Class-এ লগইন → Teacher Dashboard → **Hybrid Question Maker**। Hybrid-এ আপনি নিজে নিজে ঢুকে যাবেন, "Signed in as …" দেখাবে এবং ওপরে "← Back to Math Class" লিংক থাকবে।
2. একটি ছবি (JPG/PNG/WEBP) বা PDF দিন। নির্দেশনার ঘরটি **ঐচ্ছিক**, খালি রাখলেও পুরো প্রক্রিয়া নিজে চলে। চাইলে লিখতে পারেন (যেমন "ক্লাস ১০ এর জন্য সহজ প্রশ্ন")। সেটা শুধু ওই আপলোডের জন্য।
3. **Start processing** চাপুন। "Progress" অংশে ধাপগুলো দেখাবে: পাঠ্য বের করা → (ছবি/স্ক্যান পেজে) পরিষ্কার করা ও OCR → AI → যাচাই → সংরক্ষণ।
4. শেষ হলে নিচে প্রশ্নগুলো আসে। প্রতিটির অবস্থা: **Ready** / **Needs review** / **Has errors**।
   - **Image Required:** যে প্রশ্নে চিত্র/গ্রাফ লাগবে সেটার পাশে ইংরেজিতে `Image Required` লেখা আসে। AI কখনো ছবি বানায় না।
   - OCR/AI-এর অনিশ্চিত অংশ সতর্কবার্তায় দেখায়। **Approve** না চাপা পর্যন্ত "Needs review" প্রশ্ন টেস্টে যায় না। উত্তর না থাকলে নিজে বেছে দিতে হবে।
5. এডিট করুন, প্রশ্ন যোগ/মুছুন, নির্বাচন করুন, "Save for later" দিন।
6. **Use selected in Math Class** বা **Use all in Math Class** চাপলে একই ট্যাবে Math Class-এর **Hybrid Question Bank** পেজ খোলে, আপনার নির্বাচনসহ।
7. সেই পেজে `Image Required` প্রশ্নে **Attach image** চাপুন। আপনার বিদ্যমান Image Library থেকে বাছুন বা নতুন আপলোড করুন (একই ইমেজ সার্ভিস, একই Cloudinary)। ছবি যোগ না হওয়া পর্যন্ত ওই প্রশ্ন টেস্টে যোগ করা যায় না।
8. **Choose a draft test** থেকে টেস্ট বাছুন → **Add selected to test**। প্রশ্ন আগে "My Questions"-এ (ডুপ্লিকেট হলে বিদ্যমানটাই ব্যবহার হয়), তারপর বিদ্যমান `import_into_test` দিয়ে টেস্টে যায়। **Published** টেস্ট তালিকায় আসে না, তাতে যোগও করা যায় না।
9. টেস্ট দেওয়া/Draft→Publish আগের মতোই। কিছু বদলায়নি।

একই ছবি/PDF আবার দিলে ডুপ্লিকেট প্রশ্ন আবার সংরক্ষিত হয় না ("N duplicate(s) were skipped")।

---

## ১০. সাধারণ সমস্যা ও সমাধান

| লক্ষণ | কারণ | সমাধান |
|---|---|---|
| Dashboard-এ বাটন চাপলে "not set up yet" | Math Class `.env`-এ তিনটি `HYBRID_*` নেই বা `HYBRID_SSO_SECRET` ৩২ অক্ষরের কম | `.env` ঠিক করে PythonAnywhere-এ Reload |
| Hybrid-এ "sign-in link expired or already used" | টোকেন ৬০ সেকেন্ডের/একবারের; রিলোড বা ব্যাক-বাটনে পুনর্ব্যবহার | Math Class থেকে আবার বাটন চাপুন |
| সবসময় "invalid_token" | দুই পাশে `HYBRID_SSO_SECRET`/issuer/audience মেলেনি, বা দুই সার্ভারের ঘড়ির পার্থক্য ৫ সেকেন্ডের বেশি | মান হুবহু মেলান; ঘড়ি ঠিক আছে কি দেখুন |
| Hybrid Question Bank পেজে "Could not reach the server" | ব্যাকএন্ড ঘুমিয়ে ছিল; বা CORS | ১ মিনিট পর আবার চেষ্টা; `HYBRID_ALLOWED_ORIGINS`-এ **Math Class origin**ও আছে কি দেখুন |
| ব্রাউজার কনসোলে CORS ত্রুটি | origin তালিকায় নেই / শেষে `/` বা পাথ আছে / `http` বনাম `https` | শুধু `https://host` লিখুন, কমা দিয়ে আলাদা |
| Math Class পেজে কিছু লোড হয় না, কনসোলে "Content Security Policy" | `HYBRID_API_URL` ভুল বা বদলেছে | `.env` ঠিক করে Reload (CSP স্বয়ংক্রিয়ভাবে ওই এক origin-ই অনুমতি দেয়) |
| Hybrid ফ্রন্টএন্ড ফাঁকা বা API-তে পৌঁছায় না | `VITE_API_BASE_URL` ভুল, বা CSP-র `connect-src` ভিন্ন URL | দুটো মেলান, Static Site আবার deploy করুন |
| `/health/ready` ব্যর্থ, MongoDB বার্তা | URI ভুল / পাসওয়ার্ড এনকোড হয়নি / Network Access বন্ধ | ধাপ ৩ আবার দেখুন |
| ব্যাকএন্ড চালু হয়েই বন্ধ, লগে "HYBRID_SSO_SECRET must be at least 32" | ছোট secret | ৩২+ অক্ষরের দিন |
| লগে "database name must start with hybrid" | ভুল ডাটাবেস নাম | `HYBRID_DATABASE_NAME=hybrid_question_maker` |
| কাজ ব্যর্থ: "provider_keys_exhausted" / "All API keys … paused" | সব key-র কোটা শেষ | একটু পর আবার চেষ্টা (key নিজে ফিরে আসে), আলাদা প্রজেক্টের আরও key যোগ করুন, বা `local` মোডে কিছু প্রশ্ন বের হবে |
| "does not know this model" | মডেলের নাম বর্তমানে নেই | `AI_GEMINI_DEFAULT_MODEL` ঠিক করুন (ধাপ ৬) |
| কাজ মাঝপথে থেমে গেল ("Only part of the content…") | AI কোটা শেষ হয়ে যায়; পাওয়া প্রশ্ন সংরক্ষিত আছে | পরে বাকি অংশ আবার আপলোড করুন (ডুপ্লিকেট নিজে বাদ যাবে) |
| বাংলা লেখা ভুল পড়েছে | স্ক্যানের মান কম / হাতের লেখা | স্পষ্ট ছবি দিন; ভুল অংশ "Needs review" হিসেবে চিহ্নিত হবে, নিজে ঠিক করুন |
| ভগ্নাংশ, মূল, সূত্র ঠিক আসে না | Tesseract জটিল গণিত চেনে না (সীমাবদ্ধতা) | ওই প্রশ্ন নিজে এডিট করুন। সিস্টেম এগুলোকে "যাচাইকৃত" বলে না |
| আপলোড ব্যর্থ "too large" | ফ্রি সীমা (১৫ MB/ফাইল, ৮টি) | ছোট করে বা ভাগ করে দিন |
| ব্যাকএন্ড রিস্টার্টের পর কাজ হারাল | Render Free-এ অস্থায়ী ডিস্ক | আবার আপলোড; সংরক্ষিত প্রশ্ন নিরাপদ |

---

## ১১. নিরাপত্তা ও পরিচ্ছন্নতা

- কোনো secret/URI/API key GitHub-এ তুলবেন না (`.env` গিটে নেই; `.env.example` শুধু ফাঁকা নমুনা)।
- secret সন্দেহজনক হলে Render ও PythonAnywhere-এ বদলে নতুন করে বসান।
- ব্রাউজারে কখনো MongoDB পাসওয়ার্ড, AI key বা SSO secret যায় না। এগুলো শুধু সার্ভারে থাকে।
- কোনো Admin/অ্যাডমিন ড্যাশবোর্ড নেই। শুধু একজন টিচার/মালিক।

---

## ১২. স্থানীয়ভাবে চালিয়ে দেখা (ঐচ্ছিক)

```bash
cd hybrid-question-maker/engines/go/backend-orchestrator
HYBRID_ENV=development HYBRID_STORE=memory HYBRID_AUTH_DISABLED=1 AI_PROVIDER=local go run ./cmd/orchestrator serve
# অন্য টার্মিনালে:
cd hybrid-question-maker/frontend && npm ci && VITE_API_BASE_URL=http://localhost:8080 npm run dev
```

(`HYBRID_STORE=memory` শুধু পরীক্ষার জন্য, কাজ হারিয়ে যায়।)

---

## ১৩. পরীক্ষা করা হয়েছে কী (সৎ হিসাব)

বিস্তারিত: `docs/PHASE3_REPORT.md`। সংক্ষেপে —

- **চালিয়ে পাস করেছি:** সব ইঞ্জিন ইউনিট টেস্ট, Go টেস্ট (বাস্তব Python/C++ ইঞ্জিনসহ PDF ও ছবি থেকে প্রশ্নব্যাংক পর্যন্ত), কনফর্মেন্স, ফ্রন্টএন্ড টাইপচেক/ইউনিট/বিল্ড, Math Class-এর পুরো টেস্ট স্যুট।
- **NOT TESTED:** বাস্তব Render ডিপ্লয়, Docker বিল্ড, বাস্তব MongoDB Atlas, বাস্তব AI প্রোভাইডার (Gemini ইত্যাদি), বাস্তব PythonAnywhere, বাস্তব ব্রাউজারে ক্লিক-পরীক্ষা, Math Class পেজের JavaScript একটি বাস্তব ব্রাউজারে।

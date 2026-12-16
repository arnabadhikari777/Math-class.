> ⚠️ **SUPERSEDED (AI অংশ):** Gemini-only environment তালিকা এবং `hybrid`-দিয়ে-শুরু-হওয়া ডাটাবেস-নামের নিয়ম এখন পুরনো। AI provider (Gemini/OpenAI/Groq), key, fallback ও model-এর জন্য এখন দেখুন [`PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md`](PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md) এবং আপডেট-করা `.env.example`। বাকি অংশ (Render, MongoDB, SSO) আগের মতোই।

# ফেজ ১ — Environment variable সেটআপ গাইড (বাংলা)

এই গাইডে বলা আছে: কোন variable দরকার, কোথায় বসাতে হবে, আগের MongoDB কানেকশন কীভাবে অক্ষত থাকে, Math Class-এর সাথে ইন্টিগ্রেশন কীভাবে ঠিক থাকে, এবং সব ঠিক আছে কিনা কীভাবে যাচাই করবেন।

> **সোনালি নিয়ম:** আগে থেকেই যে variable-গুলো Render-এ ও Math Class-এ বসানো আছে, **সেগুলোর নাম বা মান বদলাবেন না।** নতুন আর্কিটেকচারে নাম একই রাখা হয়েছে, তাই কিছু নতুন করে লিখতে হয় না। শুধু নিচের "নতুন" চিহ্নিত একটিই (`HYBRID_FRONTEND_URL`) যোগ করতে হবে।

## ১. কোন variable কোথায় বসে

| জায়গা | কী | কীভাবে |
|---|---|---|
| **Render → `hybrid-question-maker-api`** (Go backend) | ২ নং টেবিলের variable-গুলো | Render Dashboard → সার্ভিসটি → **Environment** |
| **Render → `hybrid-question-maker-web`** (frontend) | `VITE_API_BASE_URL`, `VITE_MATH_CLASS_URL` | Dashboard → সার্ভিসটি → **Environment** |
| **PythonAnywhere (Math Class)** | `HYBRID_*` (৪ নং টেবিল) | আপনার `.env` ফাইল / Web ট্যাবের environment — **অপরিবর্তিত** |
| **নিজের কম্পিউটারে টেস্ট** | `.env.example` কপি করে `.env` | `.env` কখনও GitHub-এ দেবেন না |

`render.yaml` ফাইলে (রিপোজিটরির root-এ) সব নাম লেখা আছে। যেগুলো `sync: false` সেগুলোর **মান Render Dashboard-এ আগে যা ছিল তা-ই থাকবে**, Git-এ কিছু যাবে না।

## ২. Backend (`hybrid-question-maker-api`) — সব variable

| Variable | দরকার? | কী | নিয়ম / উদাহরণ |
|---|---|---|---|
| `HYBRID_ENV` | হ্যাঁ (`production`) | মোড | `production`, `development`, `testing`। ফাঁকা থাকলে `production` (সবচেয়ে কড়া নিয়ম)। |
| `HYBRID_MONGODB_URI` | **হ্যাঁ — আগের মান** | MongoDB Atlas কানেকশন স্ট্রিং | শুধু Render Dashboard-এ। `mongodb+srv://…`। পাসওয়ার্ডে বিশেষ চিহ্ন থাকলে percent-encode করতে হয়। Atlas-এর `<db_password>` লেখাটা (`<` `>` সহ) বদলে আসল পাসওয়ার্ড বসান। |
| `HYBRID_DATABASE_NAME` | **হ্যাঁ — আগের মান** | ডাটাবেসের নাম | `render.yaml`-এ `hybrid_question_maker`। নামটি অবশ্যই `hybrid` দিয়ে শুরু হবে। **বদলাবেন না।** |
| `HYBRID_SECRET_KEY` | হ্যাঁ | session সাইন করার গোপন কী | কমপক্ষে ৩২ অক্ষর। Render নিজে তৈরি করে (`generateValue`)। |
| `INTERNAL_API_SECRET` | হ্যাঁ | internal ping-এর কী | কমপক্ষে ৩২ অক্ষর, `HYBRID_SECRET_KEY` থেকে আলাদা। |
| `HYBRID_SSO_SECRET` | **হ্যাঁ — আগের মান** | Math Class-এর লঞ্চ টোকেনের গোপন কী | ৩২+ অক্ষর। Math Class-এর `.env`-এর মানের সাথে **হুবহু এক**। |
| `HYBRID_SSO_ISSUER` | না | issuer | ডিফল্ট `math-class` (Math Class-এর সাথে মিলতে হবে)। |
| `HYBRID_SSO_AUDIENCE` | না | audience | ডিফল্ট `hybrid-question-maker`। |
| `HYBRID_FRONTEND_URL` | **নতুন (প্রস্তাবিত)** | HQM frontend-এর ঠিকানা | `https://hybrid-question-maker-web.onrender.com` — শুধু origin, শেষে `/` বা path নয়। Math Class-এর `.env`-এ এই নামে একই মান আছে। এই ঠিকানাকে স্বয়ংক্রিয়ভাবে CORS-এ অনুমতি দেওয়া হয়। |
| `HYBRID_ALLOWED_ORIGINS` | হ্যাঁ | যে ব্রাউজার-origin API ডাকতে পারবে | Math Class সাইট: `https://আপনার-নাম.pythonanywhere.com` (কমা দিয়ে একাধিক)। প্রোডাকশনে `*` চলবে না। |
| `GEMINI_API_KEY_1`, `_2`, `_3` | আগের মান | Gemini কী | ফেজ ১-এ কী **শুধু গোনা হয়**, কোনো Gemini অনুরোধ পাঠানো হয় না। |
| `AI_GEMINI_DEFAULT_MODEL` | আগের মান | মডেলের নাম | `render.yaml`-এ `gemini-3.5-flash-lite`। |
| `AI_GEMINI_THINKING_LEVEL` | আগের মান | `minimal/low/medium/high/off` | ডিফল্ট `minimal`। |
| `AI_GEMINI_STRUCTURED` | আগের মান | `1` বা `0` | |
| `AI_MAX_OUTPUT_TOKENS` | আগের মান | ২৫৬–৬৫৫৩৬ | `8192`। |
| `PORT` | Render নিজে দেয় | পোর্ট | হাত দেবেন না। |
| `HYBRID_LOG_LEVEL` | না | লগের স্তর | `INFO` (ডিফল্ট)। |
| `HYBRID_REQUIRED_ENGINES`, `HYBRID_ENGINES_AUTOSTART`, `HYBRID_ENGINE_RETRIES`, `HYBRID_ENGINE_HEALTH_INTERVAL_S`, `HYBRID_ENGINES_DIR` | না | ইঞ্জিন সেটিং | ডিফল্টই ঠিক; Docker image নিজে `HYBRID_ENGINES_DIR` সেট করে। |
| অন্যান্য ঐচ্ছিক | না | `HYBRID_SESSION_MINUTES`, `HYBRID_SESSION_MAX_HOURS`, `HYBRID_RATE_LIMIT_PER_MIN`, `HYBRID_API_KEYS`, `HYBRID_MONGO_TIMEOUT_MS` | `.env.example`-এ ব্যাখ্যা আছে। |

প্রতিটি variable কী করে তার সম্পূর্ণ তালিকা: `hybrid-question-maker/.env.example`। (একটি টেস্ট নিশ্চিত করে যে ওই ফাইল আর কোডে পড়া variable হুবহু মেলে।)

**আর লাগে না (সরানো হয়েছে):** ফাইল আপলোড/সাইজ লিমিট, job/worker সংখ্যা, OCR/PDF সেটিং, `AI_PROVIDER`/`AI_FALLBACK_PROVIDERS` ও OpenAI/Anthropic/অন্য provider সেটিং। Render-এ এগুলো থেকে গেলেও কোনো ক্ষতি নেই — প্রোগ্রাম এগুলো পড়ে না। চাইলে মুছে দিতে পারেন।

## ৩. Frontend (`hybrid-question-maker-web`)

| Variable | কী |
|---|---|
| `VITE_API_BASE_URL` | Go backend-এর ঠিকানা, যেমন `https://hybrid-question-maker-api.onrender.com`। (নামে "VITE" থাকলেও এখন Vite নেই — আগের নাম রাখা হয়েছে যাতে আপনার Dashboard-এর মান কাজ করতে থাকে।) |
| `VITE_MATH_CLASS_URL` | Math Class সাইটের ঠিকানা (ঐচ্ছিক; "Back to Math Class" লিঙ্ক ও সাইন-ইন পেজের বোতামের জন্য)। |
| `NODE_VERSION` | `22` |

এগুলো **গোপন নয়** (পাবলিক URL)। বিল্ডের সময় `config.json` বানাতে ব্যবহার হয়।
`render.yaml`-এর `Content-Security-Policy` লাইনের `connect-src`-এ API-র ঠিকানাটিও থাকতে হবে; আপনার API-র URL আলাদা হলে ওই লাইনও মিলিয়ে নিন।

## ৪. Math Class-এর `.env` (PythonAnywhere) — **কিছু বদলাতে হয় না**

| Variable | মান |
|---|---|
| `HYBRID_FRONTEND_URL` | HQM frontend-এর URL (উপরের মতোই) |
| `HYBRID_API_URL` | HQM backend-এর URL (`hybrid-question-maker-api` সার্ভিসের) |
| `HYBRID_SSO_SECRET` | backend-এর `HYBRID_SSO_SECRET`-এর সাথে হুবহু এক |
| `HYBRID_SSO_ISSUER`, `HYBRID_SSO_AUDIENCE` | ডিফল্ট রাখুন |
| `HYBRID_TEACHER_ID`, `HYBRID_TEACHER_NAME` | **`HYBRID_TEACHER_ID` কিছুতেই বদলাবেন না।** আগের সব প্রশ্ন এই আইডির নামে ডাটাবেসে জমা আছে; বদলালে শিক্ষক পুরনো প্রশ্ন দেখতে পাবেন না। |

Math Class-এ আজ পর্যন্ত যে ইন্টিগ্রেশন চলছে (লঞ্চ লিঙ্ক, Question Bank পেজ, ইম্পোর্ট) তার কোনো ফাইল বদলানো হয়নি।

## ৫. আগের MongoDB কানেকশন কীভাবে অক্ষত থাকে

- একই variable (`HYBRID_MONGODB_URI`, `HYBRID_DATABASE_NAME`), একই নামের collection (`hqm_questions`, `hqm_question_sets`, `hqm_sso_nonces`, `hqm_meta`; পুরনো `hqm_jobs` ছোঁয়াই হয় না), একই index।
- স্টার্টআপে প্রোগ্রাম শুধু **অনুপস্থিত** collection/index তৈরি করে। কিছু `drop`, `rename` বা মুছে ফেলা হয় না।
- ডাটাবেসে `hqm_` ছাড়া অন্য অ্যাপের collection থাকলে প্রোগ্রাম চালু হতে অস্বীকার করে (সুরক্ষা)।
- Atlas-এ **Network Access**-এ Render-এর IP-র অনুমতি লাগবে (Render ফ্রি প্ল্যানে স্থির IP নেই, তাই সাধারণত `0.0.0.0/0` রাখতে হয়) এবং ডাটাবেস ইউজারের ওই ডাটাবেসে *readWrite* অনুমতি থাকতে হবে। (এটা আপনার আগের সেটআপেই ছিল।)

## ৬. সব ঠিক আছে কিনা যাচাই করবেন যেভাবে

**ক) কনফিগ যাচাই (ইন্টারনেট ছাড়া, কোনো সিক্রেট ছাপে না):**
```
cd hybrid-question-maker/backend/go-orchestrator
./bin/hqm-orchestrator check-config
```
ভুল থাকলে সব ভুল একসাথে বলে দেয়, যেমন "`HYBRID_SECRET_KEY` is required in production and must be at least 32 characters"। কোনো পাসওয়ার্ড বা কী কখনও দেখায় না।

**খ) চালু সার্ভারে:**
1. `https://<api>.onrender.com/api/v1/health` → `"status":"ok"`
2. `https://<api>.onrender.com/api/v1/health/ready` → `"status":"ready"`; ডাটাবেস ও ৪টি ইঞ্জিন সত্যিকারভাবে পরীক্ষা করে। `503` এলে `checks` অংশে কারণ লেখা থাকে।
3. Math Class → শিক্ষক ড্যাশবোর্ড → Hybrid Question Maker খুলুন। পেজে দেখবেন: **Connected**, **Database** কার্ডে আপনার ডাটাবেসের নাম ও collection-গুলোর সংখ্যা, **Gemini** কার্ডে কী-এর সংখ্যা ("Requests sent: 0"), **Engines** টেবিলে ৪টি ইঞ্জিন `ready`।
4. Math Class-এর Question Bank পেজ আগের মতোই প্রশ্ন দেখায়।

## ৭. সাধারণ ভুল

| লক্ষণ | কারণ |
|---|---|
| শুরুতেই `HYBRID_MONGODB_URI still contains a placeholder` | `<db_password>`/`USERNAME` বদলানো হয়নি |
| `HYBRID_DATABASE_NAME must start with 'hybrid'` | নাম `hybrid` দিয়ে শুরু নয় |
| "This sign-in link has expired or was already used" | লঞ্চ লিঙ্ক ৬০ সেকেন্ডের ও একবারের; Math Class থেকে আবার খুলুন |
| ব্রাউজারে CORS ত্রুটি | `HYBRID_ALLOWED_ORIGINS`-এ Math Class-এর origin নেই, বা শেষে `/` আছে |
| Math Class বাটন ক্লিকে কিছু হয় না | Math Class-এর `HYBRID_SSO_SECRET` ও backend-এরটি মেলেনি, বা ৩২ অক্ষরের কম |
| প্রথম লোড ধীর | Render ফ্রি সার্ভিস ১৫ মিনিট নিষ্ক্রিয় থাকলে ঘুমায়; পেজ "Try again" বোতাম দেখায় |

## Phase 1.1 — Shared MongoDB database

- `HYBRID_DATABASE_NAME` এখন **যেকোনো বৈধ MongoDB database name** হতে পারে (`hybrid` prefix লাগবে না)।
- অন্য অ্যাপের collection থাকলেও HQM চালু হবে; শুধু `hqm_*` collection-গুলো তৈরি/ব্যবহার করে।
- `HYBRID_DB_ALLOW_NONEMPTY` আর দরকার নেই (deprecated)।
- Render Dashboard-এ `HYBRID_DATABASE_NAME` সেট করুন — `render.yaml`-এ hard-code নেই (`sync: false`)।
- বিস্তারিত: `PHASE1_1_MONGODB_COMPATIBILITY.md`, `PHASE1_1_RENDER_CONFIGURATION.md`

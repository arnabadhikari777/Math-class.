> ⚠️ **SUPERSEDED (AI অংশ):** AI/Gemini-সংক্রান্ত নির্দেশনা ও key-সংখ্যার সীমা (১০টি) এখন পুরনো। AI provider (Gemini/OpenAI/Groq), key, fallback ও model-এর জন্য এখন দেখুন [`PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md`](PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md) এবং আপডেট-করা `.env.example`। বাকি অংশ (Render, MongoDB, SSO) আগের মতোই।

# ফেজ ১ — Render ডিপ্লয়মেন্ট গাইড (বাংলা)

> এই ফেজে আমি (বা কোনো টুল) আপনার লাইভ সার্ভিসে কিছু ডিপ্লয় করিনি। নিচের ধাপগুলো আপনি নিজে করবেন। **Math Class PythonAnywhere-এই থাকছে; সেখানে কিছু বদলাতে হবে না** (URL একই থাকলে)।

## ১. কী ডিপ্লয় হচ্ছে

একটি Render প্রজেক্টে **দুটি সার্ভিস** (নাম আগের মতোই, তাই Render বিদ্যমান সার্ভিস আপডেট করবে, নতুন বানাবে না):

| সার্ভিস | ধরন | ভেতরে কী |
|---|---|---|
| `hybrid-question-maker-api` | Docker Web Service | **Go** orchestrator + ইঞ্জিন: Python (Gemini), Rust ও C++ (উত্তর যাচাই), Java (এক্সপোর্ট) |
| `hybrid-question-maker-web` | Static Site | সাধারণ HTML + CSS + JavaScript (framework নেই) |

**একটিই কনফিগারেশন ফাইল:** রিপোজিটরির root-এর `render.yaml`। আগের দুটো বাড়তি ফাইল (`hybrid-question-maker/deployment/render.yaml`, `render.flask-legacy.yaml`) মুছে ফেলা হয়েছে যাতে দ্বন্দ্ব না থাকে।

## ২. শুরুর আগে (নিরাপত্তা)

1. আপনার আগের ZIP (`Math-class_updated_with_notification_improvements.zip`) যত্ন করে রাখুন — এটাই পুরো ব্যাকআপ।
2. **Atlas-এর `HYBRID_MONGODB_URI` ও `HYBRID_DATABASE_NAME` বদলাবেন না।** ফেজ ১ ডাটাবেসের কিছু মোছে বা বদলায় না; তবুও চাইলে Atlas-এ একটি snapshot/backup নিয়ে রাখতে পারেন।
3. Math Class-এর `HYBRID_TEACHER_ID` বদলাবেন না (পুরনো প্রশ্ন ওই আইডির নামে)।

## ৩. ধাপে ধাপে

**ধাপ ১ — কোড GitHub-এ দিন।** নতুন ZIP-এর ফাইলগুলো আপনার আগের রিপোজিটরিতে (যেটা Render-এর সাথে যুক্ত) কমিট ও পুশ করুন। `.env` ফাইল বা কোনো গোপন তথ্য কমিট করবেন না (`.gitignore` এগুলো আটকায়)।

**ধাপ ২ — Render Blueprint সিঙ্ক।** Render Dashboard → **Blueprints** → আপনার Blueprint → **Sync** (বা সার্ভিস দুটিতে `autoDeploy: true` থাকায় পুশ করলেই নিজে থেকে বিল্ড শুরু হতে পারে)। প্রথম বিল্ড বেশি সময় নিতে পারে, কারণ Docker image-এ Go, Rust, C++ ও Java একসাথে বিল্ড হয়।

**ধাপ ৩ — URL মিলিয়ে নিন।** আপনার সার্ভিসের আসল URL `render.yaml`-এর `<== URL` চিহ্নিত জায়গার মান থেকে আলাদা হলে (Render নাম ব্যস্ত থাকলে শেষে এলোমেলো অক্ষর বসায়):
- `hybrid-question-maker-api` → `HYBRID_FRONTEND_URL` = frontend-এর আসল URL
- `hybrid-question-maker-web` → `VITE_API_BASE_URL` = API-র আসল URL, এবং `Content-Security-Policy` হেডারের `connect-src`-এও একই API URL
- Math Class (PythonAnywhere) `.env` → `HYBRID_FRONTEND_URL`, `HYBRID_API_URL` ওই আসল URL, তারপর Web অ্যাপ **Reload**

**ধাপ ৪ — Environment বসান/মিলিয়ে নিন।** বিস্তারিত তালিকা: `PHASE1_ENV_SETUP_BN.md`। বাধ্যতামূলক: `HYBRID_MONGODB_URI`, `HYBRID_SSO_SECRET`, `HYBRID_ALLOWED_ORIGINS` (আগের মান) ও `VITE_MATH_CLASS_URL`।

**ধাপ ৫ — Deploy শেষে পরীক্ষা।**
1. `https://<api>.onrender.com/api/v1/health` → `{"ok":true,"data":{"status":"ok",…}}`
2. `https://<api>.onrender.com/api/v1/health/ready` → `"status":"ready"`। ভিতরে `engines.not_ready` ও `engines.not_installed` খালি, `database.status` ok।
3. Math Class → শিক্ষক লগইন → Hybrid Question Maker খুলুন → ড্যাশবোর্ডে সবকিছু সবুজ (Connected, ৪টি ইঞ্জিন `ready`)।
4. Math Class-এর "Hybrid Question Bank" পেজে আগের প্রশ্নগুলো দেখা যাচ্ছে কিনা দেখুন।
5. Render **Logs**-এ JSON লাইন দেখবেন (`"msg":"hqm-orchestrator listening"`, `"engine ready"`)। কোনো পাসওয়ার্ড/কী লগে থাকে না।

## ৪. সমস্যা হলে

| লক্ষণ | কী দেখবেন |
|---|---|
| Build ব্যর্থ | Render Logs-এ কোন stage (go / rust / cpp / java) ব্যর্থ হয়েছে দেখুন। মেমরি কম হলে ফ্রি প্ল্যানে Rust/C++ বিল্ড ধীর/ব্যর্থ হতে পারে — তখন Render-এ আবার "Deploy latest commit" দিন। |
| `health/ready` = 503, `not_installed` | ইঞ্জিন image-এ নেই — বিল্ড অসম্পূর্ণ; Logs দেখুন |
| `health/ready` = 503, `database` down | `HYBRID_MONGODB_URI` ভুল, পাসওয়ার্ডে বিশেষ চিহ্ন percent-encode হয়নি, বা Atlas Network Access-এ Render-কে অনুমতি দেওয়া হয়নি |
| শুরুতেই বন্ধ, লগে `invalid configuration` | তালিকাভুক্ত variable ঠিক করুন (সিক্রেট ছাপা হয় না) |
| ডাটাবেস নিয়ে `does not belong to Hybrid Question Maker` | `HYBRID_DATABASE_NAME` অন্য অ্যাপের ডাটাবেস দেখাচ্ছে; `hybrid` দিয়ে শুরু ডেডিকেটেড ডাটাবেস দিন |
| ব্রাউজারে CORS ত্রুটি | `HYBRID_ALLOWED_ORIGINS` / `HYBRID_FRONTEND_URL` যাচাই করুন |
| ফ্রন্টএন্ড "Cannot reach the server" | ফ্রি সার্ভিস ঘুমিয়ে ছিল — প্রায় এক মিনিট পরে **Try again**। বারবার হলে `VITE_API_BASE_URL` ও CSP `connect-src` ঠিক আছে কিনা দেখুন |
| একটি ইঞ্জিন `unavailable` | ড্যাশবোর্ডের Engines টেবিলে `last_error` দেখুন; Go নিজে সর্বোচ্চ ৫ মিনিটে ৫ বার পুনরায় চালু করার চেষ্টা করে |

## ৫. পিছিয়ে যাওয়া (rollback)

Render → সার্ভিস → **Deploys** → আগের সফল ডিপ্লয়ে **Rollback**। ডাটাবেস কাঠামো একই (একই collection ও index) বলে আগের ও নতুন ব্যাকএন্ড একই ডাটাবেসে চলতে পারে — `tests/legacy_database_compat.py`-এর পরীক্ষায় এর একদিকের প্রমাণ আছে (পুরনো ব্যাকএন্ডে তৈরি ডাটাবেসে নতুনটি চলে)।

## ৬. যেভাবে নিজের কম্পিউটারে যাচাই করবেন

```
# প্রয়োজন: go 1.22+, rust (cargo), cmake + g++, JDK 17+, python3, node 20+
hybrid-question-maker/deployment/build-engines.sh        # সব বিল্ড + প্রতিটির নিজস্ব টেস্ট
hybrid-question-maker/tests/run-all.sh                   # পুরো টেস্ট সুট (MongoDB থাকলে সেটিসহ)
```

## ৭. কী করা হয়নি / সীমাবদ্ধতা (সৎভাবে)

- Docker image এই পরিবেশে বিল্ড করা যায়নি (Docker ছিল না)। প্রতিটি অংশ আলাদাভাবে বিল্ড ও টেস্ট হয়েছে এবং image-এর ফাইল-বিন্যাস অনুকরণ করে Go সার্ভার সেখান থেকে চালিয়ে দেখা হয়েছে; **Render-এর প্রথম বিল্ডই আসল Dockerfile-এর প্রথম পরীক্ষা।**
- MongoDB Atlas-এ নয়, স্থানীয় MongoDB 7.0.34-এ টেস্ট হয়েছে।
- লাইভ Render বা Atlas-এ কিছু ডিপ্লয়/পরিবর্তন করা হয়নি।

## Phase 1.1 — Shared database deployment notes

1. Render Dashboard → `hybrid-question-maker-api` → Environment → `HYBRID_DATABASE_NAME` = আপনার **আসল** Atlas database name।
2. `HYBRID_MONGODB_URI` আগের মতোই রাখুন (নতুন URI বানাবেন না)।
3. অন্য অ্যাপের collection থাকলেও HQM শুধু `hqm_*` touch করবে।
4. Math Class (PythonAnywhere + SQLite) অপরিবর্তিত।

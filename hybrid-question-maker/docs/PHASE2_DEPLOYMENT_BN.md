> ⚠️ **SUPERSEDED (AI অংশ):** Gemini-only নির্দেশনা (`GEMINI_API_KEY_10` পর্যন্ত, পুরনো ত্রুটি-বার্তা, শুধু Gemini কার্ড) এখন পুরনো। AI provider (Gemini/OpenAI/Groq), key, fallback ও model-এর জন্য এখন দেখুন [`PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md`](PHASE2_1_MULTI_PROVIDER_DEPLOYMENT_BN.md) এবং আপডেট-করা `.env.example`। বাকি অংশ (Render, MongoDB, SSO) আগের মতোই।

# ফেজ ২ ডিপ্লয়মেন্ট গাইড (বাংলা)

এই গাইডে কোনো আসল পাসওয়ার্ড/কী লেখা নেই। সব গোপন মান শুধু Render Dashboard-এ বসবে, কখনো Git-এ নয়।

## ১. কী নতুন হলো (সংক্ষেপে)

* শিক্ষক শুধু **ক্লাস → বিষয় → অধ্যায় → (ঐচ্ছিক) টপিক → কঠিনতা (১–১০) → প্রশ্নের সংখ্যা** বেছে "Generate Questions" চাপেন। কোনো প্রম্পট লেখা লাগে না; প্রশ্ন সবসময় MCQ।
* Go সব নিয়ন্ত্রণ করে → Python (Gemini) প্রশ্ন লেখে → Rust ও C++ আলাদাভাবে উত্তর যাচাই করে → প্রশ্ন Question Set-এ সেভ হয়।
* নতুন পেজ: **Create questions, Question sets, Find questions, Categories, System**।
* সব তারিখ-সময় **ভারতীয় সময় (IST, UTC+05:30)**-এ দেখায়।
* নতুন কোনো আবশ্যিক Environment Variable **নেই**। আগের সব মান যেমন আছে তেমনই থাকবে।

## ২. Render-এ Environment Variables

**API সার্ভিস (`hybrid-question-maker-api`)** – আগের মানগুলোই থাকবে:

| Key | কাজ |
|---|---|
| `HYBRID_ENV` | `production` |
| `HYBRID_MONGODB_URI` | আপনার Atlas কানেকশন (শুধু Dashboard-এ) |
| `HYBRID_DATABASE_NAME` | **আপনার আসল বিদ্যমান ডাটাবেসের নাম** |
| `HYBRID_SECRET_KEY`, `INTERNAL_API_SECRET` | Render নিজে তৈরি করে (generateValue) |
| `HYBRID_SSO_SECRET` | Math Class-এর `.env`-এর মানের সঙ্গে **হুবহু এক** (৩২+ অক্ষর) |
| `HYBRID_SSO_ISSUER` / `HYBRID_SSO_AUDIENCE` | `math-class` / `hybrid-question-maker` |
| `HYBRID_FRONTEND_URL` | HQM ফ্রন্টএন্ডের URL |
| `HYBRID_ALLOWED_ORIGINS` | আপনার Math Class সাইট, যেমন `https://<আপনি>.pythonanywhere.com` (শেষে `/` নয়) |
| `GEMINI_API_KEY_1`, `_2`, `_3` | Gemini কী (নিচে ৩ নম্বর দেখুন) |
| `AI_GEMINI_DEFAULT_MODEL` | মডেলের নাম (বর্তমান মান `gemini-3.5-flash-lite`) |
| `AI_GEMINI_THINKING_LEVEL` | `minimal` – মডেল না নিলে ইঞ্জিন নিজে ছাড়াই আবার চেষ্টা করে |
| `AI_GEMINI_STRUCTURED` | `1` |
| `AI_MAX_OUTPUT_TOKENS` | `8192` |

**Static Site (`hybrid-question-maker-web`)** – `VITE_API_BASE_URL` (API-র URL), `VITE_MATH_CLASS_URL` – আগের মতোই।

## ৩. Gemini API Key Slot

* কী বসে এই নামগুলোতে: `GEMINI_API_KEY`, `GEMINI_API_KEY_1` … `GEMINI_API_KEY_10`। প্রতিটি খালি-নয় এমন ভেরিয়েবল একটি **স্লট**। একই কী দুই জায়গায় দিলে একটি স্লট ধরা হয়।
* ইঞ্জিন একটি কী দিয়ে চলে; সেই কী-র **quota/rate limit (HTTP 429)** শেষ হলে নিজে থেকে পরের স্লটে যায় (সাধারণ সীমা হলে ~৬০ সেকেন্ড, "per day" লেখা থাকলে ~১ ঘণ্টা কী-টি বিশ্রামে থাকে)। ভুল/বাতিল কী (401/403) প্রক্রিয়া চলাকালীন বাদ পড়ে।
* সব কী শেষ হলে কাজ সঙ্গে সঙ্গে থামে এবং পরিষ্কার বার্তা দেখায়: "Every Gemini API key has reached its quota…"; যতগুলো প্রশ্ন তৈরি হয়েছে সেভ থাকে (Partial)।
* কী কখনো ব্রাউজারে, লগে বা প্রশ্নের রেকর্ডে যায় না। `/system/status` শুধু সংখ্যা দেখায়।
* কী পাল্টালে Render সার্ভিস রিস্টার্ট (Manual Deploy → Restart) করুন।

## ৪. MongoDB কনফিগারেশন

* **বিদ্যমান ডাটাবেসই** ব্যবহার হবে; নতুন ডাটাবেস লাগবে না। `HYBRID_MONGODB_URI` ও `HYBRID_DATABASE_NAME` আগের মতো।
* চালু হওয়ার সময় ৫টি নতুন কালেকশন নিজে তৈরি হয় (শুধু `hqm_` দিয়ে শুরু): `hqm_categories`, `hqm_gen_questions`, `hqm_gen_sets`, `hqm_gen_jobs`, `hqm_test_attempts`। আগের `hqm_questions`, `hqm_question_sets` ও অন্য অ্যাপের কালেকশন **ছোঁয়া হয় না**।
* Atlas-এর Network Access-এ Render-এর আউটবাউন্ড IP (বা `0.0.0.0/0`, আপনার নিরাপত্তা নীতি অনুযায়ী) অনুমোদিত থাকতে হবে, আর ডাটাবেস ইউজারের read/write অনুমতি।
* কোনো মাইগ্রেশন/ডেটা কপি লাগে না। Math Class-এর SQLite ডেটা MongoDB-তে যায় না।

## ৫. ইঞ্জিন চালু হওয়া ও Health Check

1. GitHub-এ পুশ করুন; Render দুটি সার্ভিসই নতুন করে ডিপ্লয় করবে (Docker বিল্ডে Go, Rust, C++ ও Java এক সঙ্গে বিল্ড হয়; C++ বিল্ডের সময় ৩০টি শেয়ার্ড টেস্টও চলে)।
2. ব্রাউজারে খুলুন:
   * `https://<api>/api/v1/health` → সার্ভার জীবিত (`ok`)।
   * `https://<api>/api/v1/health/ready` → MongoDB ও চারটি ইঞ্জিন প্রস্তুত কি না। `ready` না এলে ৮ নম্বর (সমস্যা সমাধান) দেখুন।
   * `https://<api>/api/v1/meta/time` → সার্ভার সময় (৭ নম্বর দেখুন)।
3. HQM-এ Math Class থেকে লগইন করে **System** পেজ খুলুন: চারটি ইঞ্জিন (Gemini, Rust, C++, Java) "ready" দেখাবে; Gemini কার্ডে "key_count"/স্লট সংখ্যা থাকবে (কী নয়)।
4. Render Free প্ল্যান ~১৫ মিনিট নিষ্ক্রিয় থাকলে ঘুমিয়ে পড়ে; প্রথম রিকোয়েস্টে ৩০–৬০ সেকেন্ড লাগতে পারে।

## ৬. জেনারেশন টেস্ট (প্রথমবার)

1. **Categories** পেজ → ক্লাস বেছে **+ Add subject** (যেমন Mathematics) → বিষয়ের পাশে **+ Chapter** → অধ্যায়ের পাশে **+ Topic** (ঐচ্ছিক)। অথবা নিজের তালিকা **Import** বক্সে পেস্ট করুন (ফরম্যাট: `docs/curriculum-import-template.json`)। *অ্যাপ নিজে কোনো সিলেবাস/অধ্যায়-তালিকা দেয় না – এগুলো আপনার দেওয়া তথ্য।*
2. **Create questions** → ক্লাস, বিষয়, অধ্যায়, কঠিনতা (যেমন ৩), সংখ্যা (যেমন ৩) বেছে **Generate Questions**।
3. প্রগ্রেস বার দেখাবে; শেষে "Open question set"। প্রতিটি প্রশ্নের পাশে অবস্থা: **Verified / Needs review / Not verified / Verification error**।
   * "Verified" মানে Rust ও C++ দুই ইঞ্জিনই স্বাধীনভাবে হিসাব মিলিয়েছে (শুধু গণনা/সমীকরণভিত্তিক প্রশ্নে সম্ভব)। ইতিহাস/বিজ্ঞানের তথ্য-প্রশ্ন সাধারণত "Not verified" – এটি স্বাভাবিক ও সৎ; শিক্ষক নিজে দেখে "Approve answer" দিন।
4. প্রশ্ন সেটে: **Answer key** ট্যাব, **Take a test** (উত্তর লুকানো থাকে, Submit-এর পরে স্কোর), **Save for later**।
5. **Find questions** পেজে ক্লাস/বিষয়/অধ্যায়/টপিক/কঠিনতা/তারিখ/Verification একসঙ্গে ফিল্টার করে দেখুন।
6. যদি প্রথমবারেই ব্যর্থ হয়, ৮ নম্বরের তালিকা মিলিয়ে নিন। লাইভ Gemini-র সঙ্গে প্রথম পরীক্ষা **আপনাকেই করতে হবে** – এই বিল্ডে Google-এ সংযোগ করে পরীক্ষা করা যায়নি।

## ৭. IST (ভারতীয় সময়) যাচাই

1. `https://<api>/api/v1/meta/time` খুলুন: `utc` আর `ist_display`-এর মধ্যে **ঠিক ৫ ঘণ্টা ৩০ মিনিট** তফাত থাকবে; `timezone` = `Asia/Kolkata`।
2. HQM → **System** → "Now: … IST" আপনার ফোনের ঘড়ির সঙ্গে মেলান।
3. একটি প্রশ্ন-সেট বানিয়ে "Created … IST" সময় মেলান। তারিখ ফিল্টারে আজকের তারিখ দিলে আজ তৈরি প্রশ্নগুলো আসবে (রাত ১২:০০–৫:৩০ IST-এর প্রশ্নও আজকের তারিখেই পড়ে)।
4. Math Class: নতুন কাজ (অ্যাক্টিভিটি লগ, নোটিফিকেশন, পরীক্ষার জমা-সময়, অ্যানাউন্সমেন্ট) IST-তে দেখাবে। **পুরোনো রেকর্ড** আগের সময়ই দেখাবে (কারণ তাদের সঠিক টাইমজোন জানা নেই এবং ডেটা বদলানো হয়নি)।
   * যদি জানেন সার্ভার তখন UTC-তে চলত (PythonAnywhere সাধারণত তাই), PythonAnywhere-এর `.env`-এ `MATHCLASS_LEGACY_NAIVE_TZ=UTC` যোগ করে Web app Reload দিন → পুরোনো রেকর্ডও **দেখানোর সময়** IST-তে রূপান্তরিত হবে (ডেটাবেস অপরিবর্তিত)। না চাইলে লাইনটি মুছে দিন।

## ৮. সাধারণ সমস্যা ও সমাধান

| লক্ষণ / বার্তা | কারণ ও সমাধান |
|---|---|
| `Question generation is not configured` (503) | MongoDB যুক্ত হয়নি। `/health/ready` দেখুন; `HYBRID_MONGODB_URI`, `HYBRID_DATABASE_NAME`, Atlas Network Access ঠিক করুন। |
| `No working Gemini API key…` / `ai_not_configured` | `GEMINI_API_KEY_1..` খালি বা ভুল। Dashboard-এ বসিয়ে রিস্টার্ট করুন। |
| `Every Gemini API key has reached its quota…` | সব কী-র সীমা শেষ। কিছুক্ষণ পরে আবার চেষ্টা করুন বা আরেকটি কী যোগ করুন। তৈরি হওয়া প্রশ্ন সেভ আছে। |
| `The AI declined…` / `ai_request_rejected` | মডেলের নাম ভুল (`AI_GEMINI_DEFAULT_MODEL`) অথবা কনটেন্ট ব্লক। মডেলের নাম মিলিয়ে দেখুন। |
| `The AI service is not answering reliably` | নেটওয়ার্ক/Google সমস্যা; আবার চেষ্টা করুন। |
| `A generation is already running` | একই শিক্ষকের একটি কাজ চলছে। অপেক্ষা করুন বা **Stop** চাপুন। |
| `The server restarted while this job was running` | Render রিস্টার্ট/ঘুম। যা তৈরি হয়েছিল তা সেভ আছে; আবার Generate দিন। |
| সব প্রশ্ন "Verification error" | Rust/C++ ইঞ্জিন চলছে না। System পেজে ইঞ্জিনের অবস্থা ও Render লগ দেখুন; ডিপ্লয় আবার করুন। |
| "No subjects yet for Class X" | স্বাভাবিক – আগে বিষয়/অধ্যায় যোগ বা Import করুন। |
| `category_in_use` | ক্যাটাগরিতে প্রশ্ন/সাব-ক্যাটাগরি আছে, তাই মুছবে না। **Archive** করুন। |
| লগইনে "session expired" / 401 | Math Class থেকে আবার লগইন করুন; `HYBRID_SSO_SECRET` দুই জায়গায় হুবহু এক কি না দেখুন। |
| ব্রাউজারে CORS/নেটওয়ার্ক ত্রুটি | `HYBRID_ALLOWED_ORIGINS`, `HYBRID_FRONTEND_URL` এবং ফ্রন্টএন্ডের CSP-তে API URL মিলিয়ে নিন (`render.yaml`-এর `<== URL` চিহ্নিত জায়গা)। |
| নতুন ডিপ্লয়ের পরেও পুরোনো পেজ | ব্রাউজারে হার্ড রিফ্রেশ (Ctrl+Shift+R); `index.html` ক্যাশ হয় না, কিন্তু `assets` একদিন ক্যাশ থাকে। |
| Math Class-এ সময় ৫:৩০ ঘণ্টা পিছনে (পুরোনো রেকর্ডে) | ৭ নম্বরের শেষ অংশ – `MATHCLASS_LEGACY_NAIVE_TZ`। |

## ৯. Math Class (PythonAnywhere)

* শুধু কোড আপডেট (ফাইল আপলোড) ও Web app **Reload** – ডেটাবেস মাইগ্রেশন নেই।
* শিক্ষক লগইন/SSO, পরীক্ষা, নোটিফিকেশন, Image Library অপরিবর্তিত। বদলেছে কেবল সময় লেখা/দেখানোর ৪৪টি ফাইল (`hybrid-question-maker/tests/verify_math_class_unchanged.py` সঠিক তালিকা যাচাই করে)।
* একটি পুরোনো টেস্ট (`test_old_unused_add_questions_template_is_gone`) মূল আপলোডেও ব্যর্থ হয়; ফেজ ২-এর সঙ্গে সম্পর্কহীন।

# Phase 2.1 — মাল্টি-প্রোভাইডার AI ডিপ্লয়মেন্ট গাইড (বাংলা)

> এই গাইডটি আগের `PHASE1_DEPLOYMENT_BN.md`, `PHASE1_ENV_SETUP_BN.md` ও `PHASE2_DEPLOYMENT_BN.md`-এর AI-সংক্রান্ত অংশের **বদলে** ব্যবহার করুন।
> **এই গাইডে কোথাও আসল API key লেখা নেই।** উদাহরণের সব মান ফাঁকা বা কাল্পনিক।

---

## ০. সংক্ষেপে: কী বদলাল?

| আগে (Phase 2) | এখন (Phase 2.1) |
|---|---|
| প্রশ্ন লিখত শুধু **Google Gemini** | **Gemini, OpenAI, Groq** — যেটা খুশি, একসাথেও |
| একটা provider-এর কোটা শেষ হলে প্রশ্ন তৈরি থামত | কোটা শেষ হলে একই provider-এর **পরের key**, তারপর **পরের provider** |
| শুধু ১০টি Gemini key | প্রতিটি provider-এর **নিজস্ব key-পুল**, যত খুশি key |
| System পেজে শুধু "Gemini" কার্ড | **"AI providers"** কার্ড: প্রতিটি provider-এর অবস্থা, model, key সংখ্যা, শেষ সফল অনুরোধ |
| মাঝপথে থেমে যাওয়া কাজ আবার শুরু করা যেত না | **"বাকি প্রশ্নগুলো তৈরি করুন"** বোতাম: শুধু যে কয়টি বাকি সেগুলোই তৈরি হয় |

**যা একই থাকল:** শুধু MCQ (চারটি অপশন, একটি উত্তর), ১০টি কঠিনতার স্তর, Class → Subject → Chapter → Topic, Question Set, টেস্ট মোড, IST সময়, Rust ও C++ দিয়ে স্বাধীন উত্তর-যাচাই, Math Class-এর SSO। **কোন provider প্রশ্ন লিখল তা যাচাইকে এড়াতে পারে না** — প্রতিটি প্রশ্ন একই কড়া নিয়মে পাস করে এবং Rust + C++ দুটোই যাচাই করে।

**আপনার বর্তমান Gemini সেটিং কিছু না বদলালেও আগের মতোই চলবে।** OpenAI/Groq সম্পূর্ণ ঐচ্ছিক।

---

## ১. কোন Environment Variable লাগবে?

Render ড্যাশবোর্ডে: **hybrid-question-maker-api → Environment**।

### ক) আগে থেকেই যা আছে (বদলাবেন না)
`HYBRID_MONGODB_URI`, `HYBRID_DATABASE_NAME`, `HYBRID_SECRET_KEY`, `INTERNAL_API_SECRET`, `HYBRID_SSO_SECRET`, `HYBRID_FRONTEND_URL`, `HYBRID_ALLOWED_ORIGINS`, `HYBRID_ENV=production`।

> **`HYBRID_DATABASE_NAME`:** ডাটাবেসের নাম `hybrid` দিয়ে শুরু হতে **হবে না** — যেকোনো বৈধ নাম চলে। অন্য অ্যাপের সাথে একই ডাটাবেস শেয়ার করা যায়; HQM শুধু নিজের `hqm_*` কালেকশনে হাত দেয়।
> **`HYBRID_DB_ALLOW_NONEMPTY` আর লাগে না।** ড্যাশবোর্ডে থাকলে ক্ষতি নেই (শুধু একটি সতর্কবার্তা আসে), তবে মুছে দিতে পারেন।

### খ) AI-এর জন্য (সব ঐচ্ছিক; Gemini-only সেটআপে কিছুই যোগ করতে হবে না)

| Variable | কাজ | উদাহরণ / ডিফল্ট |
|---|---|---|
| `GEMINI_API_KEY_1`, `_2`, `_3` … | Gemini key (যত খুশি নম্বর) | আপনার key |
| `OPENAI_API_KEY_1`, `_2` … | OpenAI key | আপনার key |
| `GROQ_API_KEY_1`, `_2` … | Groq key | আপনার key |
| `AI_DEFAULT_PROVIDER` | আগে কোনটা চেষ্টা হবে | `gemini` (ডিফল্ট) |
| `AI_FALLBACK_PROVIDERS` | ব্যর্থ হলে কোন ক্রমে পরেরগুলো | `openai,groq` |
| `AI_PROVIDER_FALLBACK_ENABLED` | অন্য provider-এ যাওয়া চালু/বন্ধ | `true` (ডিফল্ট) |
| `AI_GEMINI_DEFAULT_MODEL` | Gemini model | `gemini-3.5-flash-lite` |
| `AI_OPENAI_DEFAULT_MODEL` | OpenAI model | ফাঁকা = `gpt-4.1-mini` |
| `AI_GROQ_DEFAULT_MODEL` | Groq model | ফাঁকা = `llama-3.3-70b-versatile` |
| `AI_PROVIDER_TIMEOUT_SECONDS` | প্রতি অনুরোধের সময়সীমা (৫–৩০০) | `60` |
| `AI_PROVIDER_MAX_RETRIES` | নেটওয়ার্ক/5xx ত্রুটিতে একই key-তে পুনঃচেষ্টা (০–৫) | `2` |

আরও (ঐচ্ছিক) সেটিং: `AI_GEMINI_THINKING_LEVEL`, `AI_GEMINI_STRUCTURED`, `AI_OPENAI_STRUCTURED`, `AI_GROQ_STRUCTURED`, `AI_OPENAI_REASONING_EFFORT`, `AI_GROQ_REASONING_EFFORT`, `AI_MAX_OUTPUT_TOKENS`, `AI_TEMPERATURE`, `AI_MAX_KEY_SLOTS`, `AI_KEY_PERMISSION_COOLDOWN_SECONDS` — প্রতিটির ব্যাখ্যা `PHASE2_1_PROVIDER_CONFIGURATION.md`-এ এবং সম্পূর্ণ তালিকা `.env.example`-এ।

> ⚠️ `AI_GEMINI_BASE_URL`, `AI_OPENAI_BASE_URL`, `AI_GROQ_BASE_URL` — এগুলো **শুধু স্থানীয় টেস্টের জন্য**। প্রোডাকশনে এগুলো **উপেক্ষা করা হয়** (key যাতে কখনো অন্য সার্ভারে না যায়)। ড্যাশবোর্ডে রাখবেন না; থাকলে স্টার্টআপ লগে একটি সতর্কবার্তা আসবে, সার্ভিস বন্ধ হবে না।

---

## ২. Gemini API key যোগ করা

1. Google AI Studio-তে (`aistudio.google.com/apikey`) গিয়ে একটি API key বানান। *(সাইটের ইন্টারফেস বদলাতে পারে।)*
2. Render → **Environment → Add Environment Variable**।
3. Key: `GEMINI_API_KEY_1` — Value: আপনার key। **Save Changes**।
4. আরও key থাকলে `GEMINI_API_KEY_2`, `GEMINI_API_KEY_3`, … যত খুশি। একটির কোটা শেষ হলে পরেরটি স্বয়ংক্রিয়ভাবে ব্যবহার হবে।
5. একই key দুই জায়গায় দিলেও সেটি একবারই গণনা হয়।

## ৩. OpenAI API key যোগ করা

1. `platform.openai.com/api-keys`-এ গিয়ে key বানান। (OpenAI অ্যাকাউন্টে বিলিং/ক্রেডিট থাকা দরকার।)
2. Render-এ `OPENAI_API_KEY_1` = আপনার key। আরও থাকলে `OPENAI_API_KEY_2`, …
3. Model দিতে চাইলে `AI_OPENAI_DEFAULT_MODEL` (পরের অংশ দেখুন)।

## ৪. Groq API key যোগ করা

1. `console.groq.com/keys`-এ গিয়ে key বানান।
2. Render-এ `GROQ_API_KEY_1` = আপনার key। আরও থাকলে `GROQ_API_KEY_2`, …
3. Groq-এর বিনা-মূল্যের স্তরে দৈনিক ও মিনিট-ভিত্তিক সীমা আছে — সীমা ছুঁলে সিস্টেম নিজেই পরের key/provider-এ যায়।

> **Key-এর নিরাপত্তা:** key শুধু Render-এর Environment-এ রাখুন। কোডে, চ্যাটে, স্ক্রিনশটে বা গিটে দেবেন না। সিস্টেম কোথাও key দেখায় না (লগ, API উত্তর, ড্যাশবোর্ড, ডাটাবেস — কোথাও না)। ভুলে প্রকাশ হয়ে গেলে সাথে সাথে provider-এর সাইটে key বাতিল করে নতুন বানান।

---

## ৫. Default provider ঠিক করা

`AI_DEFAULT_PROVIDER` = `gemini` অথবা `openai` অথবা `groq`।
- ফাঁকা রাখলে `gemini`।
- সব প্রশ্ন প্রথমে এই provider-এর key দিয়ে চেষ্টা হয়।
- এই provider-এর কোনো key না থাকলে এবং fallback চালু থাকলে স্বয়ংক্রিয়ভাবে পরের সেট-করা provider ব্যবহার হয়।

## ৬. Fallback ক্রম ঠিক করা

`AI_FALLBACK_PROVIDERS` = কমা দিয়ে ক্রম, যেমন `openai,groq`।

**কীভাবে কাজ করে (একটি প্রশ্নের জন্য):**
```
Gemini key 1 → (কোটা শেষ) → Gemini key 2 → (কোটা শেষ) → OpenAI key 1 → (সমস্যা) → Groq key 1
```
- প্রতিটি provider **সর্বোচ্চ একবার** চেষ্টা হয় — কোনো লুপ নেই।
- যে provider-এর key নেই সেটি এড়িয়ে যাওয়া হয়।
- ফাঁকা রাখলে: অন্য সব provider (`gemini, openai, groq` ক্রমে, শুধু যেগুলোর key আছে)।

**Fallback বন্ধ করতে:** `AI_PROVIDER_FALLBACK_ENABLED=false`। তখন শুধু default provider ব্যবহার হবে; সেটি ব্যর্থ হলে প্রশ্ন তৈরি পরিষ্কার ত্রুটিসহ থামবে ("fallback বন্ধ আছে" লেখা থাকবে) — চুপচাপ অন্য provider-এ যাবে না।

**একটি জরুরি নিশ্চয়তা:** provider ব্যর্থ হলেও **আগে তৈরি হওয়া প্রশ্ন হারায় না, নকলও হয় না** — প্রতিটি প্রশ্ন আলাদা অনুরোধে তৈরি হয় এবং তৈরি হওয়া মাত্র সংরক্ষিত হয়।

---

## ৭. Model নির্বাচন

| Variable | ফাঁকা থাকলে |
|---|---|
| `AI_GEMINI_DEFAULT_MODEL` | `gemini-3.5-flash-lite` |
| `AI_OPENAI_DEFAULT_MODEL` | `gpt-4.1-mini` |
| `AI_GROQ_DEFAULT_MODEL` | `llama-3.3-70b-versatile` |

- Model-এর নাম সময়ের সাথে বদলায়/বন্ধ হয়। **আপনার অ্যাকাউন্টে যেটি চালু আছে সেটিই বসান** (provider-এর ডকুমেন্টেশনে model-তালিকা দেখুন)।
- ভুল/বন্ধ model দিলে সিস্টেম "Model not available" জানায়, **বারবার চেষ্টা করে না**, এবং পরের provider-এ যায়।
- ড্যাশবোর্ডের "AI providers" কার্ডে প্রতিটি provider-এর **ব্যবহৃত model** দেখা যায়।
- নামে শুধু অক্ষর, সংখ্যা, `.` `_` `-` (এবং OpenAI/Groq-এ `:` `/`) চলে; অদ্ভুত নাম স্টার্টআপেই ধরা পড়ে।

---

## ৮. Provider সংযোগ যাচাই

**ধাপ ১ — সার্ভিস প্রস্তুত কি না:** ব্রাউজারে `https://<আপনার-api>.onrender.com/api/v1/health/ready` — `"status": "ready"` দেখলে চারটি ইঞ্জিনই চালু।

**ধাপ ২ — কনফিগারেশন:** HQM-এ লগইন করে **System** মেনু → **AI providers** কার্ড। প্রতিটি provider-এর জন্য:

| অবস্থা | অর্থ |
|---|---|
| **Ready** | key আছে ও ব্যবহারযোগ্য, জানা কোনো সমস্যা নেই |
| **Rate-limited** | সব key সাময়িকভাবে সীমায় — "retry in about N s" দেখায়, নিজে ঠিক হবে |
| **Key rejected** | key ভুল/বাতিল, অথবা অ্যাক্সেস/বিলিং সমস্যা |
| **Unavailable** | provider-এ পৌঁছানো যাচ্ছে না / বারবার ত্রুটি |
| **Not configured** | কোনো key নেই |

কার্ডে আরও থাকে: কয়টি key ব্যবহারযোগ্য, model, **শেষ সফল অনুরোধ (IST)**, শেষ সমস্যার ধরন।

**ধাপ ৩ — আসল সংযোগ-পরীক্ষা:** এই কার্ড বা ইঞ্জিনের পাশের **Check health** বোতাম **কোনো provider-কে অনুরোধ পাঠায় না** (তাই খরচও হয় না)। অর্থাৎ **Ready = key আছে**, "key সঠিক" নয়। আসল পরীক্ষার জন্য **Create questions** থেকে **১টি** প্রশ্ন তৈরি করুন। সফল হলে কার্ডে ওই provider-এর "Last success" সময় বসে যাবে।

---

## ৯. Quota ও authentication ত্রুটি চেনা ও সারানো

প্রশ্ন তৈরির বার্তায় provider-এর নাম ও সমস্যার ধরন থাকে, যেমন:
*"Every configured AI provider has reached its quota or rate limit (gemini: rate_limited, openai: model_not_found). Try again in about 40 seconds."*

| বার্তা / অবস্থা | কারণ | কী করবেন |
|---|---|---|
| **Rate limit reached** (`rate_limited`) | মিনিট-ভিত্তিক সীমা | কিছুক্ষণ অপেক্ষা; সিস্টেম নিজে আবার চেষ্টা করে। বেশি key যোগ করলে কমে |
| **Quota used up** (`quota_exhausted`) | দৈনিক সীমা বা ক্রেডিট শেষ | পরদিন/বিলিং ঠিক করার পর; অন্য key বা provider যোগ করুন |
| **API key rejected** (`auth_invalid`) | key ভুল, মেয়াদোত্তীর্ণ বা বাতিল | provider-এর সাইটে নতুন key বানিয়ে Render-এ বদলান। **নোট:** বাতিল key সার্ভিস রিস্টার্ট না হওয়া পর্যন্ত বাদ থাকে |
| **Access denied** (`permission_denied`) | বিলিং/প্রজেক্ট/দেশ-অঞ্চলের সমস্যা | provider-এর কনসোলে বিলিং ও অনুমতি দেখুন; key প্রায় ৩০ মিনিট বিশ্রামে থাকে |
| **Model not available** (`model_not_found`) | model-নাম ভুল বা বন্ধ | `AI_..._DEFAULT_MODEL` ঠিক করুন |
| **Provider error / Could not be reached** | provider-এর সাময়িক সমস্যা বা নেটওয়ার্ক | কিছুক্ষণ পর; fallback চালু থাকলে অন্য provider কাজ চালায় |
| **Invalid answer** (`bad_output`) | AI সঠিক MCQ-ফরম্যাটে লেখেনি | এমন প্রশ্ন **কখনও সংরক্ষিত হয় না**। বারবার হলে model বদলান (Groq-এ `AI_GROQ_STRUCTURED=json` রাখুন) |
| **Declined by the provider** (`blocked`) | provider-এর নিরাপত্তা-নীতিতে আটকেছে | আলাদা বিষয়/পরিসরে চেষ্টা করুন |

**মাঝপথে থেমে গেলে:** Create questions পেজে "N টির মধ্যে M টি তৈরি হয়েছে" দেখাবে এবং **"Create the remaining K questions"** বোতাম আসবে। এটি **একই কাজ ও একই সেট** চালিয়ে শুধু বাকিগুলো তৈরি করে — আগের প্রশ্ন বদলায় না, নকল হয় না। সার্ভার রিস্টার্ট হলেও (Render-এর বিশ্রাম/ডিপ্লয়) আগে তৈরি প্রশ্নগুলো থাকে এবং সেটটি আবার ব্যবহারযোগ্য হয়।

---

## ১০. বিদ্যমান Render প্রজেক্টে ডিপ্লয়

> ✅ নতুন সার্ভিস বানানোর দরকার নেই। বিদ্যমান `hybrid-question-maker-api`-ই আপডেট হবে।

1. এই প্রজেক্টের কোড (`Math-class_HQM2_phase2_1.zip`-এর বিষয়বস্তু) আপনার গিট রিপোজিটরিতে পুশ করুন — যেভাবে আগে করতেন।
2. **`render.yaml` সম্পর্কে:** আগের `AI_GEMINI_DEFAULT_MODEL`, `AI_GEMINI_THINKING_LEVEL`, `AI_GEMINI_STRUCTURED`, `AI_MAX_OUTPUT_TOKENS` এখন `sync: false` — অর্থাৎ **ড্যাশবোর্ডের মান আর Blueprint দিয়ে মুছবে/বদলাবে না**। আপনার বর্তমান মান যেমন আছে তেমনই থাকবে।
   *(ছোট সতর্কতা: Render Blueprint-এর `sync: false` আচরণ আমি এখান থেকে যাচাই করতে পারিনি। Blueprint সিঙ্কের সময় Render যদি কোনো মান চায়, ড্যাশবোর্ডের বর্তমান মানই দিন।)*
3. নতুন provider/ক্রম/model — Render → **Environment → Add Environment Variable** দিয়ে যোগ করুন (অংশ ১-খ)। *এগুলো ইচ্ছাকৃতভাবে `render.yaml`-এ নেই, যাতে Blueprint কখনও এগুলোর ওপর হাত না দেয়।*
4. **Save Changes**। Render নতুন ডিপ্লয় শুরু করবে (না করলে **Manual Deploy → Deploy latest commit**)।
5. ডিপ্লয় শেষে:
   - `/api/v1/health/ready` → `ready` কি না দেখুন।
   - HQM → **System** মেনু → **AI providers** কার্ড দেখুন।
   - **১টি** প্রশ্ন তৈরি করে আসল সংযোগ যাচাই করুন।
6. **ফ্রন্টএন্ড:** `hybrid-question-maker-web` স্ট্যাটিক সাইট নতুন কমিটে নিজে নতুন করে বিল্ড হবে; আলাদা সেটিং লাগে না।
7. **Math Class (PythonAnywhere):** কিছু বদলাতে হবে না। SSO-র মান (`HYBRID_SSO_SECRET` ইত্যাদি) আগের মতোই।

---

## ১১. সাধারণ সমস্যা

| লক্ষণ | সম্ভাব্য কারণ ও সমাধান |
|---|---|
| সার্ভিস চালুই হচ্ছে না; লগে "invalid configuration" | বার্তাটি **কোন variable ভুল** তা নাম ধরে বলে (মান দেখায় না)। সেটি ঠিক করুন। উদাহরণ: `AI_DEFAULT_PROVIDER` শুধু `gemini`/`openai`/`groq` হতে পারে |
| `/health/ready` → 503, `not_ready: ["gemini-engine"]` | ইঞ্জিন চালু হয়নি বা কনফিগে সত্যিকারের ভুল আছে। System মেনুর ইঞ্জিন-তালিকা ও লগ দেখুন |
| "AI providers" কার্ডে "Live status appears after the first engine health check" | স্বাভাবিক — কিছুক্ষণ পর (বা gemini-engine-এর পাশে **Check health** চাপলে) যুক্ত হবে |
| প্রশ্ন তৈরি: "No AI provider API key is configured" | কোনো provider-এর key নেই — অংশ ২–৪ |
| সব provider "Not configured" অথচ key দিয়েছেন | Variable-এর নাম ঠিক কি না দেখুন (`GEMINI_API_KEY_1`, `OPENAI_API_KEY_1`, `GROQ_API_KEY_1`); মান ফাঁকা নয়, আর ডিপ্লয় শেষ হয়েছে |
| "…_BASE_URL is set but is ignored in production" (লগে সতর্কতা) | ওই variable মুছে দিন — প্রোডাকশনে এটি কাজ করে না |

---

## ১২. নিরাপত্তা ও ডাটার নিয়ম (সংক্ষেপে)

- API key শুধু ইঞ্জিনের ভেতরে থাকে; ব্রাউজার, লগ, ত্রুটির বার্তা, ডাটাবেস — কোথাও যায় না।
- Key শুধু provider-এর **নিজস্ব সরকারি ঠিকানায়** যায়; কোনো environment variable দিয়ে তা অন্যত্র ঘোরানো যায় না। রিডাইরেক্টও অনুসরণ করা হয় না।
- প্রতিটি প্রশ্নের সাথে **কোন provider ও model লিখেছে** তা সংরক্ষিত হয় (key নয়) এবং প্রশ্নের তথ্যে "Written by …" হিসেবে দেখা যায়।
- Provider যে-ই হোক: প্রশ্ন কড়া MCQ-নিয়মে পাস না করলে সংরক্ষিত হয় না, এবং `VERIFIED` হতে Rust ও C++ **দুটোরই** সম্মতি লাগে। বিরোধ হলে `NEEDS_REVIEW`; ইঞ্জিন না থাকলে কখনই `VERIFIED` নয়।
- সময় UTC-তে সংরক্ষিত, দেখানো হয় IST-তে (`Asia/Kolkata`)।

---

## ১৩. কী পরীক্ষা হয়েছে, আর কী হয়নি (সততার সাথে)

**হয়েছে (স্বয়ংক্রিয় টেস্ট, mock provider দিয়ে):** তিন provider-এর অনুরোধ/উত্তরের ফরম্যাট, key-রোটেশন, fallback, ত্রুটি-শ্রেণিবিন্যাস, নিরাপত্তা (URL, রিডাইরেক্ট, key-ফাঁস), Go + Rust + C++ + Python + ফ্রন্টএন্ড + আসল MongoDB, বিভিন্ন টাইমজোনে IST। বিস্তারিত: `PHASE2_1_TEST_RESULTS.md`।

**হয়নি:**
- **আসল Gemini / OpenAI / Groq API-তে কোনো অনুরোধ পাঠিয়ে পরীক্ষা করা হয়নি** (এই পরিবেশে কোনো key বা ইন্টারনেট-অ্যাক্সেস ছিল না)। অ্যাডাপ্টারগুলো সংশ্লিষ্ট provider-এর সরকারি ডকুমেন্টেশন অনুযায়ী লেখা, কিন্তু প্রথম আসল ডিপ্লয়ে **১টি প্রশ্ন তৈরি করে** তা নিশ্চিত করে নিন (অংশ ৮)।
- আসল Render, Docker ইমেজ বিল্ড, MongoDB Atlas, PythonAnywhere — কোনোটিতেই পরীক্ষা হয়নি। Dockerfile-এর ফাইল-বিন্যাস হুবহু অনুকরণ করে একটি প্রোডাকশন-মোড সিমুলেশন চালানো হয়েছে (তা-ও Docker নয়)।
- Default model-এর নামগুলো (`gpt-4.1-mini`, `llama-3.3-70b-versatile`, `gemini-3.5-flash-lite`) সময়ের সাথে পুরনো হতে পারে — তাই অংশ ৭ অনুযায়ী নিজের model বসানো ভালো।

বাকি সীমাবদ্ধতার তালিকা: `PHASE2_1_KNOWN_LIMITATIONS.md`।

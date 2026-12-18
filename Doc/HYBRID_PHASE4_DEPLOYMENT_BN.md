# Hybrid Question Maker — Phase 4 ডিপ্লয়মেন্ট গাইড (বাংলা)

এই গাইডে Render-এ কোন কোন Environment Variable দিতে হবে, Gemini কীভাবে চালু ও যাচাই করবেন, টোকেন কীভাবে পড়বেন এবং কোনো সমস্যা হলে কীভাবে কারণ খুঁজবেন — ধাপে ধাপে লেখা আছে।

> **নিরাপত্তা:** কোনো API key এই ফাইলে, ZIP-এ বা GitHub-এ লিখবেন না। key শুধু Render Dashboard-এর Environment ট্যাবে বসাবেন। নিচের `PASTE_YOUR_KEY_HERE` শুধু উদাহরণ।

---

## ১. Render-এ কোন Environment Variable সেট করতে হবে

Render → **hybrid-question-maker-api** → **Environment**। নিচের টেবিলের মান হুবহু দিন।

| Variable | মান | কেন |
|---|---|---|
| `AI_PROVIDER` | `gemini` | **এটি না দিলে সিস্টেম অফলাইন "local" রিডার ব্যবহার করে** — Gemini-তে কোনো অনুরোধই যায় না। (আগের `deployment/render.yaml`-এ ভুলে `local` লেখা ছিল; এখন ঠিক করা হয়েছে।) |
| `GEMINI_API_KEY_1` | `PASTE_YOUR_KEY_HERE` | প্রথম key। কোটা শেষ হলে সিস্টেম নিজে `_2`, `_3`-তে যায়। |
| `GEMINI_API_KEY_2`, `GEMINI_API_KEY_3` | (ঐচ্ছিক) | অতিরিক্ত free key |
| `AI_GEMINI_DEFAULT_MODEL` | `gemini-3.5-flash-lite` | মডেলের নাম **স্পষ্টভাবে** দেওয়া থাকে; সিস্টেম কখনো চুপচাপ অন্য মডেল বসায় না। |
| `AI_GEMINI_THINKING_LEVEL` | `minimal` | Gemini 3.x মডেল "thinking" টোকেন খরচ করে, যা আউটপুট সীমার ভেতর পড়ে। `minimal` দিলে উত্তরের জন্য জায়গা থাকে। |
| `AI_GEMINI_STRUCTURED` | `1` | Gemini-কে বলা হয় আমাদের নির্দিষ্ট JSON কাঠামোতে উত্তর দিতে। |
| `AI_MAX_OUTPUT_TOKENS` | `8192` | প্রতি অনুরোধে আউটপুট সীমা |
| `AI_CHUNK_CHARS` | `6000` | প্রতি অনুরোধে কতটুকু লেখা যাবে (ছোট = বেশি অনুরোধ) |
| `AI_MAX_MCQ_CHUNKS` | `12` | এক আপলোডে সর্বোচ্চ অনুরোধ (free কোটা রক্ষা)। বেশি পেজ থাকলে বাকিটা "অপেক্ষমাণ" থাকে, হারিয়ে যায় না। |
| `AI_FALLBACK_PROVIDERS` | `compat,local` | Gemini ব্যর্থ হলে পরের ধাপ। `local` = বিনামূল্যের সাধারণ রিডার; এর ফল **"Basic reading"** লেবেলে দেখায়, কখনো Gemini বলে দেখায় না। |
| `HYBRID_MONGODB_URI`, `HYBRID_DATABASE_NAME` | আপনার Atlas মান | ডাটাবেস |
| `HYBRID_ALLOWED_ORIGINS` | ফ্রন্টএন্ডের URL | CORS |

ঐচ্ছিক (ডিফল্ট বন্ধ): `AI_VERIFY_LLM=1` দিলে SymPy যে প্রশ্নের উত্তর যাচাই করতে পারে না, সেগুলোর জন্য আলাদা একটি AI-সমাধান চাওয়া হয় (বাড়তি কোটা খরচ; `AI_VERIFY_MAX_CALLS=20` সীমা)।

**নতুন ভেরিয়েবল:** `AI_GEMINI_THINKING_LEVEL`, `AI_GEMINI_STRUCTURED`, `AI_VERIFY_LLM`, `AI_VERIFY_MAX_CALLS`, `AI_CHUNK_MIN_CHARS`। Go অর্কেস্ট্রেটর এগুলো (এবং `AI_PROVIDER`, `GEMINI_API_KEY*`, `AI_GEMINI_DEFAULT_MODEL`, `AI_FALLBACK_PROVIDERS`) স্বয়ংক্রিয়ভাবে Python AI Engine-এ পৌঁছে দেয় — সোর্স কোড বদলাতে হয় না। একটি টেস্ট (`shared/conformance`) এটি প্রতিবার পরীক্ষা করে।

Environment বদলানোর পর Render **Save → Deploy** করুন।

---

## ২. Gemini কনফিগার করা

1. <https://aistudio.google.com/apikey> থেকে free API key নিন।
2. Render-এ `GEMINI_API_KEY_1`-এ বসান।
3. উপরের টেবিলের বাকি মান বসান।

## ৩. সঠিক মডেল ID কীভাবে যাচাই করবেন

মডেলের নাম ভুল হলে Gemini HTTP 404 দেয় এবং Technical Details-এ `provider_misconfigured` দেখাবে। নিজে যাচাই করতে (নিজের কম্পিউটারের টার্মিনালে; key শুধু আপনার টার্মিনালে):

```bash
curl -s -H "x-goog-api-key: PASTE_YOUR_KEY_HERE" \
  https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite
```

উত্তরে `"supportedGenerationMethods"`-এর ভেতরে `generateContent` থাকতে হবে। না থাকলে বা 404 এলে `AI_GEMINI_DEFAULT_MODEL` বদলান (যেমন `gemini-2.5-flash-lite`) এবং ঠিক করা মডেলের নাম লিখে রাখুন।

> আমরা Google-এর ডকুমেন্টেশনে `gemini-3.5-flash-lite` নামটি পেয়েছি (GA, জুলাই ২০২৬)। তবে **free tier-এ আপনার প্রজেক্টে এটি চালু কি না** এবং কোটা কত — তা আপনার AI Studio-র Rate limits পেজ থেকে নিজে দেখে নিন; আমরা লাইভ API-তে পরীক্ষা করতে পারিনি।

## ৪. Gemini-ই যে সক্রিয় provider তা কীভাবে যাচাই করবেন

Orchestrator-এ একটি একক অপারেশন চালান (আপনার `HYBRID_API_KEYS`-এর একটি key দিয়ে):

```bash
curl -s -X POST https://<আপনার-api>.onrender.com/api/v1/jobs \
  -H "Authorization: Bearer <আপনার-HYBRID_API_KEY>" -H "Content-Type: application/json" \
  -d '{"engine":"ai-engine","operation":"list_models","input":{"params":{"check_live":true,"provider":"gemini"}}}'
```

তারপর `GET /api/v1/jobs/<job_id>` দেখুন। `result`-এ থাকবে:

- `"active_provider": "gemini"` — **পরের কাজ আসলেই Gemini-তে যাবে**।
- `"active_is_full_ai": true`
- `"active_provider": "local"` মানে `AI_PROVIDER` সেট হয়নি বা key নেই → আবার ধাপ ১ দেখুন।
- `live.default_model.generate_content: true` মানে মডেলটি লাইভ API-তে আছে এবং `generateContent` সমর্থন করে।

## ৫. AI জেনারেশন পরীক্ষা

1. Teacher Dashboard → Hybrid Question Maker → একটি ছোট PDF আপলোড করুন (যেখানে ২–৩টি প্রশ্ন আছে)।
2. কাজ শেষ হলে স্ট্যাটাস প্যানেলে "N questions found" দেখাবে।
3. **Technical details** খুলুন: `AI provider used: gemini`, `Model used: gemini-3.5-flash-lite`, `Finish reason: STOP` থাকলে সফল।
4. যদি `AI provider used: local` ও উপরে "Basic text recognition was used…" বার্তা আসে → Gemini কাজ করেনি; ধাপ ৭ দেখুন।

## ৬. Input/Output টোকেন কীভাবে পড়বেন

Technical details-এ দুই ধরনের সংখ্যা আলাদা দেখানো হয়:

| লাইন | মানে |
|---|---|
| **Tokens reported by the provider** | Gemini নিজে যা জানিয়েছে (`input`, `output`, `thinking`)। এটিই আসল। |
| **Estimated input tokens (not from the provider)** | আমাদের আনুমানিক হিসাব; শুধু ধারণার জন্য। |
| **AI requests** | এই কাজে মোট কতটি API কল হয়েছে |

- যদি লেখা থাকে **"unavailable (the provider reported none)"** তবে Gemini কোনো গণনা পাঠায়নি — এটি "০" নয়।
- Input অনেক, Output প্রায় ০ থাকলে নিচের ধাপ ৭ দেখুন।
- `thinking` টোকেন বেশি হলে `AI_GEMINI_THINKING_LEVEL=minimal` রাখুন।

## ৭. Gemini-র ত্রুটি চেনা (Technical details-এর `Error` / `Part N failed` লাইন)

| কোড | অর্থ | করণীয় |
|---|---|---|
| `provider_output_truncated` | আউটপুট সীমায় উত্তর শেষ হয়নি (প্রায়ই thinking টোকেনে ভরে গেছে) | সিস্টেম নিজে অংশটি অর্ধেক করে আবার চেষ্টা করে। বারবার হলে `AI_MAX_OUTPUT_TOKENS` বাড়ান, `AI_GEMINI_THINKING_LEVEL=minimal` নিশ্চিত করুন। |
| `provider_empty_response` | Gemini কোনো টেক্সট দেয়নি | একবার স্বয়ংক্রিয় পুনঃচেষ্টা হয়; তারপরও হলে কিছুক্ষণ পর Retry |
| `provider_blocked_safety` / `_prompt` / `_recitation` / `_other` | Gemini-র ফিল্টার আটকেছে | ওই অংশ অন্য provider-এ যায় (fallback); না হলে পেজটি আলাদা করে দেখুন |
| `provider_rate_limited` / `provider_keys_exhausted` | free কোটা শেষ | পরের key/provider-এ যায়; সবই শেষ হলে অপেক্ষা করুন, তারপর **Continue processing** |
| `provider_auth_failed` | key ভুল/বাতিল | Render-এ key আবার বসান |
| `provider_misconfigured` | মডেলের নাম ভুল বা URL ভুল | ধাপ ৩ |
| `provider_unsupported_config` / "structured_output_rejected_retried_plain" | Gemini JSON-schema অপশন নেয়নি; সিস্টেম একবার সাধারণ অনুরোধে চালিয়েছে | কিছু করতে হবে না; চাইলে `AI_GEMINI_STRUCTURED=0` |
| `provider_invalid_json` / `invalid_ai_response` | উত্তর আমাদের কাঠামোয় মেলেনি | একবার স্বয়ংক্রিয় মেরামত হয়; তারপর Retry |
| `partial_processing` | শুধু অংশবিশেষ প্রসেস হয়েছে | **Continue processing** চাপুন — শুধু বাকি অংশ পাঠানো হয়, আগের প্রশ্ন আবার তৈরি হয় না |

Technical details-এ API key বা অনুরোধের header **কখনো** দেখানো হয় না।

## ৮. MongoDB সংযোগ যাচাই

- ব্রাউজারে খুলুন: `https://<আপনার-api>.onrender.com/api/v1/health/ready`
- `"database": {"status": "ok"}` থাকতে হবে এবং সব ইঞ্জিন `ok` হতে হবে। 503 এলে `HYBRID_MONGODB_URI` ও Atlas-এর Network Access (Render-এর IP অনুমোদন) দেখুন।

## ৯. পুরো অ্যাপ পরীক্ষার তালিকা

1. Unpredictable Class থেকে "Open Hybrid Question Maker" → সাইন-ইন হয়।
2. PDF আপলোড → "N questions found", ready / need review / need an image / failed সংখ্যা।
3. প্রশ্নগুলো খুলুন → কার্ডে প্রশ্ন, চারটি অপশন, সঠিক উত্তরের ✓, স্ট্যাটাস, সোর্স (ফাইল ও পেজ)।
4. **Edit** → Subject/Topic/Difficulty আগে থেকেই বসানো ("Detected: …")। "Save" একটিই প্রধান বোতাম।
5. ছবি লাগে এমন প্রশ্ন → "Waiting for image" (Ready নয়); **More → Attach image** দিয়ে ছবি দিন।
6. কয়েকটি প্রশ্ন সিলেক্ট করুন → তখনই "Approve selected / Delete selected" দেখা যায়।
7. **Use … in Unpredictable Class** → Unpredictable Class-এর Question Bank → একটি draft test-এ Add selected to test।
8. একই PDF আবার আপলোড করলে নকল প্রশ্ন যোগ হয় না; আগের প্রশ্নে "also found in …" হিসেবে নতুন সোর্স লেখা থাকে।

## ১০. আপডেটেড ZIP ডিপ্লয় করা

1. ZIP খুলে আপনার GitHub রিপোজিটরিতে পুরোটা বসান (ফোল্ডার কাঠামো একই আছে) এবং commit/push করুন।
2. Render → **Manual Deploy → Deploy latest commit** (Docker বিল্ডে কয়েক মিনিট লাগে)।
3. Environment-এ ধাপ ১-এর নতুন ভেরিয়েবলগুলো যোগ করুন।
4. Unpredictable Class (PythonAnywhere) আপডেট করতে: `templates/teacher/hybrid/bank.html`, `static/js/hybrid_bank.js`, `static/css/hybrid_bank.css` আপলোড করে Web ট্যাবে **Reload** করুন। Unpredictable Class-এর অন্য কোনো ফাইল বদলায়নি; এই তিনটি ফাইল Hybrid-এর **নতুন** API ক্ষেত্রগুলোও পড়তে পারে, আর পুরোনো সার্ভারের সাথেও কাজ করে।
5. ধাপ ৪, ৫, ৮, ৯ আবার করে দেখুন।

## পুরোনো প্রশ্ন সম্পর্কে

আগে সংরক্ষিত প্রশ্নে নতুন ক্ষেত্র (উত্তরের উৎস, origin ইত্যাদি) নেই। সেগুলো মুছে যায়নি; আগের মতোই দেখায় এবং "Answer not verified" লেখা আর আসে না। নতুন আপলোড থেকে নতুন ক্ষেত্র ভরা হয়।

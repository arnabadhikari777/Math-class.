# Hybrid Question Maker — Phase 3 বাগ ফিক্স ডিপ্লয়মেন্ট গাইড

তারিখ: ২০২৬-১২-০৭

এই গাইডে Phase 3-এর প্রোডাকশন বাগগুলোর রুট-কজ, পরিবর্তিত ফাইল, এবং Render + PythonAnywhere-এ পুনরায় ডিপ্লয় করার ধাপ বলা আছে।

---

## ১. নিশ্চিত বাগ ও রুট-কজ

### BUG 1 — Gemini HTTP 400 (`ai_provider_failed`)
- **রুট-কজ:** ডিফল্ট মডেল `gemini-flash-lite-latest` লাইভ Gemini API-তে বৈধ মডেল ID নয়। API HTTP 400 ফেরায়।
- **ফিক্স:** ডিফল্ট মডেল `gemini-3.5-flash-lite` (অফিসিয়াল, low-cost, Dec 2026 ডকুমেন্টেশন অনুসারে)। ফলব্যাক `gemini-2.5-flash-lite`।

### BUG 2 — AI fallback কাজ করছিল না
- **রুট-কজ:** HTTP 400 (মডেল/রিকোয়েস্ট শেপ) `provider_bad_request` (non-retryable) হিসেবে ম্যাপ হচ্ছিল; রাউটার চেইন থামিয়ে দিত।
- **ফিক্স:** মডেল-সম্পর্কিত 400 → `provider_misconfigured`; `provider_bad_request` / `provider_keys_exhausted` থাকলে পরবর্তী প্রোভাইডারে যাওয়া।

### BUG 3 — Retry বাটন কাজ করছিল না
- **রুট-কজ:** `ParseOptions(old.Options)` MongoDB রাউন্ড-ট্রিপের পর (int/float, অতিরিক্ত কী) ফেল করত → `"The original options cannot be replayed"`।
- **ফিক্স:** `NormalizeStoredOptions` যোগ; retry আগে অপশন ক্লিন করে।

### BUG 4 — Status: Stopped / Stage: done / 100% (AI ফেল হলেও)
- **রুট-কজ:** `saveResult` সবসময় `Stage: done`, `Percent: 100` সেট করত; ফ্রন্টএন্ড `failed` → `"Stopped"` দেখাত।
- **ফিক্স:** ব্যর্থ স্টেপ থাকলে last failed stage রাখা; ফ্রন্টএন্ডে `"Failed"` এবং progress ≤ 99।

### BUG 5 — Engine লিস্ট দুবার
- **রুট-কজ/প্রতিরোধ:** Health-check গোরুটিনে ক্যাপচার নিরাপদ করা; response ও UI-তে নাম অনুযায়ী dedupe।

---

## ২. পরিবর্তিত ফাইল

| ফাইল | কী বদলেছে |
|------|-----------|
| `engines/python/ai-engine/src/ai_engine/config.py` | ডিফল্ট Gemini মডেল → `gemini-3.5-flash-lite` |
| `engines/python/ai-engine/src/ai_engine/providers/base.py` | মডেল-সম্পর্কিত HTTP 400 → misconfigured |
| `engines/python/ai-engine/src/ai_engine/router.py` | bad_request / keys_exhausted-এ fallback |
| `engines/python/ai-engine/tests/test_keypool.py` | নতুন fallback + ডিফল্ট মডেল টেস্ট |
| `engines/go/.../internal/service/pipeline.go` | ব্যর্থ জবে done/100% না দেখানো |
| `engines/go/.../internal/service/options.go` | `NormalizeStoredOptions` |
| `engines/go/.../internal/api/handlers.go` | retry-এ normalize; health/engines dedupe |
| `frontend/src/app.ts` | Failed লেবেল, progress, engine dedupe |

---

## ৩. GitHub আপডেট

```bash
# লোকালে এক্সট্রাক্ট করা প্রজেক্ট থেকে
cd Math-class.-main
git add -A
git status   # শুধু উপরের ফাইলগুলো আছে কিনা দেখুন
git commit -m "fix(hybrid): Gemini model, fallback, retry, job status, engine list (Phase 3)"
git push origin main
```

---

## ৪. Render Backend পুনরায় ডিপ্লয়

1. Render Dashboard → **hybrid-question-maker-api** (Docker Web Service)।
2. **Manual Deploy** → **Deploy latest commit** (বা autoDeploy চালু থাকলে push-এর পর অপেক্ষা)।
3. Logs-এ `orchestrator serve` ও engine discovery দেখুন; `/api/v1/health` 200 হতে হবে।

### Environment variables (Backend)

**প্রয়োজনীয় (আগে থেকেই থাকা উচিত):**

- `HYBRID_ENV=production`
- `HYBRID_MONGODB_URI` (Atlas URI)
- `HYBRID_DATABASE_NAME=hybrid_question_maker`
- `HYBRID_SECRET_KEY`
- `INTERNAL_API_SECRET`
- `HYBRID_SSO_SECRET` (Unpredictable Class-এর সাথে একই)
- `HYBRID_ALLOWED_ORIGINS` (frontend + PythonAnywhere origin)
- `HYBRID_WORK_DIR=/data/work`
- `AI_PROVIDER=gemini`
- `AI_FALLBACK_PROVIDERS=compat,local` (বা আপনার পছন্দ)
- `GEMINI_API_KEY_1` (এবং চাইলে `_2`, `_3`)

**ঐচ্ছিক / নতুন সুপারিশ:**

- `AI_GEMINI_DEFAULT_MODEL=gemini-3.5-flash-lite` (কোডে ইতিমধ্যে ডিফল্ট; স্পষ্ট করে রাখতে পারেন)
- `AI_GEMINI_MODELS=gemini-3.5-flash-lite,gemini-2.5-flash-lite`
- `AI_COMPAT_BASE_URL`, `AI_COMPAT_MODELS`, `COMPAT_API_KEY_1` (compat fallback ব্যবহার করলে)
- `AI_TIMEOUT_S`, `AI_MAX_RETRIES`, `AI_MAX_OUTPUT_TOKENS`

**সরানোর দরকার নেই** কোনো env; পুরনো `gemini-flash-lite-latest` সেট করা থাকলে উপরের মানে আপডেট করুন।

---

## ৫. Render Frontend পুনরায় ডিপ্লয়

1. **hybrid-question-maker-web** (Static Site)।
2. Build: `npm ci && npm run build` (Blueprint অনুসারে)।
3. `VITE_API_BASE_URL` = আসল backend URL (CSP `connect-src`-এর সাথে মিল রাখুন)।
4. `VITE_MATH_CLASS_URL` = PythonAnywhere সাইট URL।

---

## ৬. PythonAnywhere

Unpredictable Class SSO/ইন্টিগ্রেশন কোডে কোনো বাধ্যতামূলক পরিবর্তন নেই। শুধু নিশ্চিত করুন:

- `.env`-এ `HYBRID_SSO_SECRET` Render-এর সাথে একই।
- Hybrid বাটন যে frontend URL-এ রিডাইরেক্ট করে সেটি সঠিক।

---

## ৭. টেস্ট করার উপায়

### Gemini API
1. Backend-এ বৈধ `GEMINI_API_KEY_1` দিন।
2. Teacher SSO → PDF আপলোড → MCQ জব।
3. সফল হলে result-এ `provider: gemini`, `model: gemini-3.5-flash-lite`।

### Fallback
1. সাময়িকভাবে ভুল মডেল: `AI_GEMINI_DEFAULT_MODEL=gemini-flash-lite-latest`।
2. জব চালান → Gemini 400 → compat/local-এ যাওয়া উচিত (কনফিগ অনুসারে)।
3. সব প্রোভাইডার বন্ধ থাকলে স্পষ্ট `ai_provider_failed` এরর, কোনো নকল MCQ নয়।

### Retry
1. AI স্টেজে ফেল করান।
2. **Try again** চাপুন → নতুন জব, আগের অপশন সংরক্ষিত; সোর্স ফাইল না থাকলে "upload again" মেসেজ।

### Status
- সফল: **Succeeded**, 100%, Stage: done।
- ব্যর্থ: **Failed**, progress < 100, Stage = ব্যর্থ স্টেপের নাম।

### Engines
- Advanced → Engines: প্রতিটি ইঞ্জিন **একবার** (ai-engine, image-processing, mcq-engine, ocr-engine, pdf-extraction)।

### সম্পূর্ণ PDF → MCQ
1. SSO লগইন।
2. PDF আপলোড + MCQ অপশন।
3. Extraction → OCR (প্রয়োজন হলে) → AI extract → validation → save।
4. Review UI-তে প্রশ্ন দেখা ও Unpredictable Class ব্যাংকে পাঠানো।

---

## ৮. টেস্ট রেজাল্ট (এই পরিবেশে)

| স্যুট | ফলাফল |
|------|--------|
| Python AI engine (`pytest tests/`) | সব পাস (৫১ টেস্ট) |
| Go orchestrator (`go test ./...`) | ok (auth, questions, tests প্যাকেজ) |
| লাইভ Gemini কল | এই স্যান্ডবক্সে API কী নেই — প্রোডাকশনে যাচাই করুন |
| Docker ইমেজ বিল্ড | Render-এ ডিপ্লয়ের সময় চলবে; লোকালে পূর্ণ Docker ঐচ্ছিক |

---

## ৯. যা প্রোডাকশনে এখনও যাচাই করতে হবে

1. আসল `GEMINI_API_KEY_*` দিয়ে end-to-end MCQ extraction।
2. Render free plan cold-start ও `/data/work` (ephemeral) আচরণ।
3. CORS/CSP: frontend origin ও backend URL মিল।
4. Compat/local fallback বাস্তব কনফিগে।

কোনো সমস্যা নিরাপদে ফিক্স করা যায়নি বলে দাবি করা হয়নি; উপরের পাঁচটি বাগ কোডে ঠিক করা হয়েছে।

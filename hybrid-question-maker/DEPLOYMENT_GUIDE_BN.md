# Hybrid Question Maker — Render + MongoDB Atlas ডিপ্লয় গাইড (বাংলা)

এই গাইডে ধাপে ধাপে দেখানো হয়েছে কীভাবে **Hybrid Question Maker Backend** (Go + Python + C++) Render-এ ডিপ্লয় করবেন এবং MongoDB Atlas-এর সাথে যুক্ত করবেন। প্রতিটি ধাপে বলা আছে **কোথায়** কী করবেন এবং **কেন** করবেন।

> **সৎ নোট:** Render ও Atlas-এর ওয়েবসাইটের বোতামের নাম বা জায়গা কিছুদিন পরপর বদলাতে পারে। নিচের ধাপগুলো তাদের ডকুমেন্টেশন অনুযায়ী লেখা। আমি আসল Render বা Atlas-এ ডিপ্লয় করে দেখতে পারিনি। তাই কোনো বোতাম না মিললে নামের কাছাকাছি অপশন খুঁজুন। শেষে "সাধারণ সমস্যা" অংশ দেখুন।

---

## সূচিপত্র
1. কী কী লাগবে (সংক্ষেপে বুঝে নিন)
2. **A. MongoDB Atlas সেটআপ**
3. **B. Render-এ ডিপ্লয়**
4. **C. Environment Variables (প্রতিটির ব্যাখ্যা)**
5. **D. ডিপ্লয় ঠিক হয়েছে কি না যাচাই**
6. **E. নিরাপত্তা**
7. সাধারণ সমস্যা ও সমাধান
8. Frontend নিয়ে তথ্য (hosting এখনো ঠিক হয়নি)

---

## ১. কী কী লাগবে

| জিনিস | কাজ |
|---|---|
| GitHub অ্যাকাউন্ট ও Repository | Render আপনার কোড GitHub থেকে নেবে |
| MongoDB Atlas অ্যাকাউন্ট | জব ও তাদের status সেভ রাখার ডাটাবেস |
| Render অ্যাকাউন্ট | Backend চালানোর সার্ভার |

**মূল ধারণা:** Backend একটিই Docker সার্ভিস। এর ভেতরে Go orchestrator, Python (PDF ও AI) এবং C++ (OCR ও Image) engine একসাথে চলে। Go orchestrator-ই সবকিছু সমন্বয় করে।

---

## A. MongoDB Atlas সেটআপ

### A১. অ্যাকাউন্ট তৈরি
1. ব্রাউজারে `https://www.mongodb.com/cloud/atlas` খুলুন।
2. **Sign up** চাপুন। Google বা ইমেইল দিয়ে খুলতে পারেন।
3. ইমেইল ভেরিফাই করুন।

### A২. Free Cluster তৈরি
1. Atlas ড্যাশবোর্ডে **Create** (বা **Build a Database / Create a cluster**) চাপুন।
2. **Free (M0)** প্ল্যান বেছে নিন।
3. Provider (AWS/Google/Azure) ও Region দিন। Render যে region-এ চালাবেন তার কাছাকাছি region নিলে দ্রুত হয় (যেমন Render Oregon হলে US West)।
4. Cluster-এর নাম রাখুন (যেমন `Cluster0`) এবং **Create** চাপুন। তৈরি হতে কয়েক মিনিট লাগে।

### A৩. Database User তৈরি (Username ও Password এখানেই বানাবেন)
> **কেন?** MongoDB-তে ঢোকার জন্য আলাদা একটি "ডাটাবেস ব্যবহারকারী" লাগে। এটা আপনার Atlas লগইনের ইউজারনেম-পাসওয়ার্ড **নয়**।

1. Atlas-এর বাঁ দিকের মেনুতে **Database Access** (Security অংশের নিচে) যান।
2. **Add New Database User** চাপুন।
3. Authentication Method: **Password**।
4. **Username** লিখুন, যেমন `hqm_user`।
5. **Password** লিখুন। **Autogenerate Secure Password** চাপলে Atlas নিজেই শক্ত পাসওয়ার্ড দেয়। পাসওয়ার্ড কপি করে নিরাপদ জায়গায় রাখুন, পরে আর দেখা যাবে না।
6. **Database User Privileges**-এ ভালো হয় সীমিত অনুমতি দেওয়া:
   - **Built-in Role** অংশে `Read and write to any database` দিলেও চলে (সহজ)।
   - আরও নিরাপদ: **Specific Privileges**-এ role `readWrite`, database `hybrid_question_maker` দিন। তাহলে এই ইউজার অন্য ডাটাবেস ছুঁতে পারবে না।
7. **Add User** চাপুন।

### A৪. Network Access (IP Access List)
> **কেন?** Atlas ডিফল্টে কাউকেই ঢুকতে দেয় না। Render-এর সার্ভারকে অনুমতি দিতে হবে। না দিলে Backend চালু হবে না এবং লগে "MongoDB is not reachable" দেখা যাবে।

1. বাঁ মেনুতে **Network Access** যান।
2. **Add IP Address** চাপুন।
3. সহজ শুরুর উপায়: **Allow Access From Anywhere** চাপুন। এতে `0.0.0.0/0` বসে। **Confirm** চাপুন।
4. **নিরাপত্তা সম্পর্কে:** `0.0.0.0/0` মানে যেকোনো আইপি থেকে চেষ্টা করা যাবে, তবে পাসওয়ার্ড ছাড়া ঢোকা যাবে না। তাই **শক্ত, লম্বা পাসওয়ার্ড** আবশ্যক। চাইলে পরে Render-এর outbound IP ঠিকানা (Render ড্যাশবোর্ডের সার্ভিস পেজে Connect/Outbound অংশে পাবেন) দিয়ে তালিকা ছোট করতে পারেন। মনে রাখুন, Render-এর IP বদলালে তালিকা আপডেট করতে হবে।
5. স্ট্যাটাস **Active** না হওয়া পর্যন্ত অপেক্ষা করুন।

### A৫. Connection String (URI) নেওয়া
1. বাঁ মেনুতে **Database** (বা Clusters) যান।
2. আপনার Cluster-এর পাশে **Connect** চাপুন।
3. **Drivers** (বা "Connect your application") বেছে নিন।
4. এমন একটি লাইন দেখাবে:

```
mongodb+srv://<db_username>:<db_password>@cluster0.abcde.mongodb.net/?retryWrites=true&w=majority&appName=Cluster0
```

5. এটি কপি করুন।

### A৬. URI-তে Username ও Password বসানো
`<db_username>` ও `<db_password>` অংশ বদলে আসল মান দিন। **< এবং > চিহ্ন মুছে ফেলুন।**

উদাহরণ (নকল মান): username `hqm_user`, password `MyS3cretPw`:

```
mongodb+srv://hqm_user:MyS3cretPw@cluster0.abcde.mongodb.net/?retryWrites=true&w=majority&appName=Cluster0
```

> আমাদের অ্যাপ আলাদা কোনো "পাসওয়ার্ড ভেরিয়েবল" চায় না। Username-Password URI-এর ভেতরেই থাকে। শুধু URL দিলেই হবে না। URL-এ **আসল Database User-এর নাম ও পাসওয়ার্ড** থাকতে হবে, আর Atlas-এ Network Access খোলা থাকতে হবে।

### A৭. পাসওয়ার্ডে বিশেষ চিহ্ন থাকলে (URL Encoding)
পাসওয়ার্ডে নিচের চিহ্ন থাকলে URI-তে সেগুলোকে কোড করে লিখতে হবে, নইলে URI ভুল হবে:

| চিহ্ন | URI-তে লিখুন |
|---|---|
| `@` | `%40` |
| `:` | `%3A` |
| `/` | `%2F` |
| `?` | `%3F` |
| `#` | `%23` |
| `%` | `%25` |
| `<` / `>` | `%3C` / `%3E` |
| স্পেস | `%20` |

উদাহরণ: পাসওয়ার্ড `p@ss:word` হলে URI-তে লিখুন `p%40ss%3Aword`।
**সহজ পরামর্শ:** শুরুতেই শুধু অক্ষর ও সংখ্যার পাসওয়ার্ড (বিশেষ চিহ্ন ছাড়া) বানালে এই ঝামেলা থাকে না।

### A৮. Database name
- Database name **URI-তে দিতে হবে না**। এটি আলাদা Environment Variable `HYBRID_DATABASE_NAME`-এ দেবেন।
- নাম অবশ্যই **`hybrid` দিয়ে শুরু** হতে হবে (যেমন `hybrid_question_maker`)। এটা ইচ্ছাকৃত নিয়ম, যাতে ভুল করে Math Class-এর ডাটাবেসে লেখা না হয়।
- নামে শুধু ইংরেজি অক্ষর, সংখ্যা, `_` ও `-` চলবে।
- ডাটাবেস আগে থেকে তৈরি করতে হবে না। অ্যাপ প্রথমবার চালু হলে নিজেই বানিয়ে নেয়।
- ডাটাবেসটি শুধু এই প্রজেক্টের জন্য আলাদা রাখুন। অন্য অ্যাপের collection আছে এমন ডাটাবেস অ্যাপ নিজেই প্রত্যাখ্যান করে।

---

## B. Render-এ ডিপ্লয়

### B১. GitHub Repository প্রস্তুত করা
1. আপনার কোড GitHub Repository-তে push করুন। এই প্রজেক্ট (`hybrid-question-maker/` ফোল্ডার) Math Class repository-র ভেতরে থাকতে পারে, বা আলাদা repository-তেও থাকতে পারে। দুই ক্ষেত্রেই নিচে বলা আছে।
2. **ভুলেও `.env` ফাইল push করবেন না।** প্রজেক্টের `.gitignore` এটি আটকায়, তবু নিজে একবার দেখে নিন। push করার আগে টার্মিনালে (প্রজেক্ট ফোল্ডারের ভেতরে):

```bash
git status
```

যদি তালিকায় `.env` দেখেন, `git add` করবেন না। MongoDB URI বা কোনো API key কোডে বা কোনো ফাইলে লিখে commit করবেন না।

### B২. Render-এ লগইন
1. `https://dashboard.render.com` খুলুন।
2. **Sign in with GitHub** চাপুন এবং Render-কে আপনার repository দেখার অনুমতি দিন।

### B৩. New Web Service তৈরি
1. ড্যাশবোর্ডের উপরে **New +** চাপুন, তারপর **Web Service** বেছে নিন।
2. **Build and deploy from a Git repository** বেছে নিন এবং **Next** চাপুন।
3. তালিকা থেকে আপনার repository বেছে নিয়ে **Connect** চাপুন।

### B৪. Root Directory, Runtime ও Dockerfile Path
এই অংশটি ঠিকভাবে দেওয়া সবচেয়ে জরুরি। Render-এর ডকুমেন্টেশন বলে, Root Directory দিলে Dockerfile Path ও Docker Build Context সেই Root Directory-র সাপেক্ষে ধরা হয়।

**ক্ষেত্র ১ — প্রজেক্ট Math Class repository-র ভেতরে `hybrid-question-maker/` ফোল্ডারে আছে (সবচেয়ে সম্ভাব্য):**

| ঘর | মান |
|---|---|
| Name | `hybrid-question-maker-api` (যা খুশি) |
| Language / Runtime | **Docker** |
| Root Directory | `hybrid-question-maker` |
| Dockerfile Path | `./deployment/Dockerfile` |
| Docker Build Context Directory | `.` |

(Root Directory ঘরটি "Advanced" অংশে থাকতে পারে।)

**যদি "Dockerfile not found" বা "failed to read dockerfile" আসে**, Render-এর পুরোনো আচরণ অনুযায়ী পাথ repository-র মূল থেকে ধরা হতে পারে। তখন বিকল্প চেষ্টা করুন:

| ঘর | মান |
|---|---|
| Root Directory | খালি রাখুন |
| Dockerfile Path | `./hybrid-question-maker/deployment/Dockerfile` |
| Docker Build Context Directory | `./hybrid-question-maker` |

**ক্ষেত্র ২ — `hybrid-question-maker` নিজেই একটি আলাদা repository (ফোল্ডারের ভেতরের জিনিস repository-র মূলে):**

| ঘর | মান |
|---|---|
| Root Directory | খালি |
| Dockerfile Path | `./deployment/Dockerfile` |
| Docker Build Context Directory | `.` |

> **কেন Docker?** Render-এর নিজস্ব runtime-এ C++ নেই। আমাদের OCR ও Image engine C++ তাই Docker লাগে। Dockerfile-ই Go, Python, C++, OpenCV ও Tesseract সব ইনস্টল করে।

### B৫. Instance (প্ল্যান) নির্বাচন
| প্ল্যান | মেমোরি | মন্তব্য |
|---|---|---|
| **Free** | 512 MB | পরীক্ষা ও ডেমোর জন্য। ১৫ মিনিট কেউ ব্যবহার না করলে ঘুমিয়ে যায়, পরের রিকোয়েস্টে চালু হতে প্রায় ১ মিনিট লাগে। ফাইল স্থায়ী থাকে না (জবের ফলাফল MongoDB-তে থাকে)। |
| **Starter** (পেইড) | 512 MB | সব সময় চালু থাকে। বাস্তব ব্যবহারে ভালো। |
| বড় প্ল্যান | 2 GB+ | বড় PDF বা একসাথে অনেক জবের জন্য। |

আমার পরীক্ষায় একটি ছোট স্ক্যান-করা নমুনা PDF প্রসেস করতে সবচেয়ে বড় engine প্রসেস ~১২০ MB নিয়েছে। তবে **বড় ও বেশি পৃষ্ঠার PDF-এ বেশি লাগবে**, আর Free-তে CPU কম। বড় কাজের জন্য প্রথমে Free-তে পরীক্ষা করে দেখুন, পরে দরকারে আপগ্রেড করুন। Render-এ মেমোরি শেষ হলে সার্ভিস রিস্টার্ট নেয় (লগে "out of memory" দেখায়)।

### B৬. Health Check Path
**Advanced** অংশে **Health Check Path** ঘরে লিখুন:

```
/api/v1/health
```

### B৭. Environment Variables যোগ করা
**Environment Variables** অংশে **Add Environment Variable** চেপে নিচের **C অংশের** সব প্রয়োজনীয় ভেরিয়েবল একে একে যোগ করুন। সবচেয়ে জরুরি দুটি: `HYBRID_MONGODB_URI` ও `HYBRID_DATABASE_NAME`।

### B৮. Deploy
1. নিচে **Create Web Service** (বা **Deploy Web Service**) চাপুন।
2. Render Docker image বানানো শুরু করবে।

### B৯. Build Logs দেখা
1. সার্ভিসের পেজে **Logs** ট্যাব বা deploy-এর লগ খুলুন।
2. প্রথমবার build-এ বেশ সময় লাগে (OpenCV, Tesseract, Go ও Python ইনস্টল হয়), কয়েক মিনিট থেকে ২০ মিনিট পর্যন্ত হতে পারে।
3. শেষের দিকে `verify-install: ALL CHECKS PASSED` দেখা গেলে বুঝবেন সব engine ও লাইব্রেরি ঠিকভাবে বসেছে। এই ধাপে কিছু ভুল থাকলে build ইচ্ছা করেই ফেল করে, তাই অর্ধেক-ভাঙা অবস্থায় ডিপ্লয় হবে না।
4. build শেষে অ্যাপ চালু হলে এমন লাইন দেখবেন:

```
"msg":"orchestrator started" ... "store":"ok"
```

`"store":"ok"` মানে MongoDB-র সাথে সংযোগ ও কাজ সফল হয়েছে।

### B১০. ডিপ্লয় সফল হয়েছে কি না যাচাই
সার্ভিসের পেজে উপরে একটি URL থাকবে, যেমন `https://hybrid-question-maker-api.onrender.com`। স্ট্যাটাস **Live** হলে **D অংশের** পরীক্ষাগুলো করুন।

---

## C. Environment Variables

Render-এর **Environment** ট্যাবে এগুলো বসাবেন। **কোনো আসল পাসওয়ার্ড বা secret এই ফাইলে বা GitHub-এ লিখবেন না।**

### প্রয়োজনীয় (এগুলো না দিলে অ্যাপ চালুই হবে না)

| নাম | কাজ | কী মান দেবেন |
|---|---|---|
| `HYBRID_MONGODB_URI` | MongoDB Atlas-এর ঠিকানা ও ইউজার-পাসওয়ার্ড | `mongodb+srv://USERNAME:PASSWORD@CLUSTER.xxxxx.mongodb.net/?retryWrites=true&w=majority` (A৬ অনুযায়ী আসল মান বসিয়ে) |
| `HYBRID_DATABASE_NAME` | কোন ডাটাবেসে ডেটা রাখবে | `hybrid_question_maker` (অবশ্যই `hybrid` দিয়ে শুরু) |
| `HYBRID_ENV` | চালানোর মোড | `production` |
| `HYBRID_SECRET_KEY` | অ্যাপের ভেতরের গোপন চাবি | কমপক্ষে ৩২ অক্ষরের এলোমেলো মান (নিচে বানানোর নিয়ম) |
| `INTERNAL_API_SECRET` | অভ্যন্তরীণ গোপন চাবি | কমপক্ষে ৩২ অক্ষর, এবং `HYBRID_SECRET_KEY` থেকে **আলাদা** |
| `HYBRID_API_KEYS` | কারা API ব্যবহার করতে পারবে | `নাম:ভূমিকা:চাবি` (নিচে ব্যাখ্যা) |

**Secret বানানোর উপায়:** নিজের কম্পিউটারের টার্মিনালে (Python ইনস্টল থাকলে):

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

এটি একটি লম্বা এলোমেলো লেখা দেবে। দুটি আলাদা মানের জন্য দুইবার চালান। (Blueprint ব্যবহার করলে Render `HYBRID_SECRET_KEY` ও `INTERNAL_API_SECRET` নিজেই বানিয়ে দেয়।)

**`HYBRID_API_KEYS` ব্যাখ্যা:** ফরম্যাট `নাম:ভূমিকা:চাবি`। ভূমিকা `admin` (সব জব দেখতে পায়) বা `user` (শুধু নিজের জব)। চাবি কমপক্ষে ৩২ অক্ষর। একাধিক হলে কমা দিয়ে আলাদা করুন:

```
HYBRID_API_KEYS=admin1:admin:এখানে-৩২+অক্ষরের-এলোমেলো-চাবি,teacher:user:আরেকটি-৩২+অক্ষরের-চাবি
```

এই চাবি ব্যবহারকারী Frontend-এ বা API রিকোয়েস্টে দেবেন। প্রতিটি চাবি আলাদা এবং গোপন রাখুন।

### প্রস্তাবিত

| নাম | কাজ | মান |
|---|---|---|
| `HYBRID_ALLOWED_ORIGINS` | কোন ওয়েবসাইট থেকে (ব্রাউজারে) API ডাকা যাবে | Frontend হোস্ট ঠিক হলে তার ঠিকানা, যেমন `https://আপনার-ফ্রন্টএন্ড.example`। `*` দেওয়া যাবে না। এখনো না থাকলে খালি রাখুন। |
| `HYBRID_WORK_DIR` | অস্থায়ী ফাইলের ফোল্ডার | `/data/work` |
| `HYBRID_MAX_JOBS` | একসাথে কয়টি জব | `1` (Free/512MB-এর জন্য) |
| `HYBRID_PAGE_WORKERS` | এক জবের ভেতরে একসাথে কয় পৃষ্ঠা | `1` |
| `HYBRID_WORK_TTL_HOURS` | পুরোনো জবের অস্থায়ী ফাইল কত ঘণ্টা পর মুছবে | ডিফল্ট `24` |

### ঐচ্ছিক (AI সেবা)
না দিলে অফলাইন "local" AI ব্যবহার হয় (সীমিত)। পাবলিক AI চাইলে ড্যাশবোর্ডে শুধু (GitHub-এ নয়):
`AI_PROVIDER` (`openai`/`anthropic`/`gemini`/`local`) এবং সংশ্লিষ্ট `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY`।

### Render নিজে যা দেয়
`PORT` — Render নিজেই বসায়। অ্যাপ এটি পড়ে সেই পোর্টে চালু হয়। আপনাকে কিছু করতে হবে না।

---

## D. Deployment Verification

নিচে `আপনার-সার্ভিস.onrender.com`-এর জায়গায় আপনার আসল Render URL বসান। কমান্ড চালান **নিজের কম্পিউটারের টার্মিনালে** (Windows-এ PowerShell/CMD বা Git Bash, Mac/Linux-এ Terminal)। `curl` না থাকলে ব্রাউজারের ঠিকানা-বারেও প্রথম দুটি লিংক খুলে দেখতে পারেন।

> Free প্ল্যানে সার্ভিস ঘুমিয়ে থাকলে প্রথম রিকোয়েস্টে ১ মিনিট পর্যন্ত লাগতে পারে। ধৈর্য ধরুন।

### D১. Health পরীক্ষা (অ্যাপ বেঁচে আছে কি?)
```bash
curl https://আপনার-সার্ভিস.onrender.com/api/v1/health
```
আশা করা উত্তর: `"status":"ok"` এবং `"ok":true`।
**কেন:** এটি শুধু দেখায় প্রোগ্রামটি চলছে। MongoDB বা engine ঠিক আছে কি না এখানে দেখা যায় না।

### D২. Readiness পরীক্ষা (সবকিছু সত্যিই তৈরি?)
```bash
curl -i https://আপনার-সার্ভিস.onrender.com/api/v1/health/ready
```
সফল হলে **HTTP 200** এবং:
```json
{"data":{"checks":{"database":{"status":"ok",...},"database_init":{"status":"ok"},"engines":{"count":4,"down":[],"status":"ok"}},"status":"ready"},"ok":true}
```
- `database: ok` মানে MongoDB-তে বাস্তবে ping সফল।
- `engines: count 4, down: []` মানে চারটি engine (pdf-extraction, ai-engine, ocr-engine, image-processing) আছে এবং উত্তর দিচ্ছে।
- কোনো একটি না থাকলে বা সাড়া না দিলে **HTTP 503** এবং `"status":"degraded"` আসে। অর্থাৎ ভুলভাবে "Ready" দেখানো হয় না। `down` তালিকায় কোনটি সমস্যা তা লেখা থাকে।

### D৩. MongoDB সংযোগ পরীক্ষা
- D২-এ `database` ও `database_init` দুটোই `ok` হলে MongoDB সংযোগ ও প্রয়োজনীয় অপারেশন (collection ও index তৈরি, লেখা-পড়া) সফল।
- Atlas-এ পাশাপাশি দেখতে পারেন: **Database → Browse Collections** → ডাটাবেস `hybrid_question_maker` এবং `hqm_jobs`, `hqm_meta` collection।
- সংযোগ না হলে অ্যাপ চালুই হয় না (লগে কারণ ও hint আসে), আর চালু অবস্থায় MongoDB চলে গেলে Readiness 503 হয়।

### D৪. Engine availability পরীক্ষা
আপনার `HYBRID_API_KEYS`-এর একটি চাবি দিয়ে:
```bash
curl -H "Authorization: Bearer আপনার-API-চাবি" "https://আপনার-সার্ভিস.onrender.com/api/v1/engines?check=true"
```
প্রতিটি engine-এর পাশে `"status":"ok"` থাকার কথা।

### D৫. API রিকোয়েস্ট পরীক্ষা (চাবি কাজ করছে কি?)
```bash
curl -H "Authorization: Bearer আপনার-API-চাবি" https://আপনার-সার্ভিস.onrender.com/api/v1/jobs
```
চাবি ঠিক থাকলে জবের তালিকা (প্রথমে খালি) আসে। ভুল বা চাবি ছাড়া হলে `401` আসে।

### D৬. Job Processing পরীক্ষা
একটি ছোট PDF দিয়ে (ফাইলটি যেখানে আছে সেখানে টার্মিনাল খুলুন):
```bash
curl -H "Authorization: Bearer আপনার-API-চাবি" \
  -F "files=@test.pdf" -F 'options={"pipeline":"normal_pdf"}' \
  https://আপনার-সার্ভিস.onrender.com/api/v1/jobs
```
উত্তরে `job_id` আসবে (যেমন `job-1234...`)। এরপর কয়েক সেকেন্ড পর:
```bash
curl -H "Authorization: Bearer আপনার-API-চাবি" https://আপনার-সার্ভিস.onrender.com/api/v1/jobs/job-1234...
```
`"status":"succeeded"` হলে জব প্রসেসিং ও MongoDB-তে সংরক্ষণ কাজ করছে। ফলাফল পেতে শেষে `/result` যোগ করুন।
স্ক্যান-করা PDF বা ছবির জন্য `"pipeline":"scanned_pdf"` বা `"image"` দিন।

> Windows CMD-তে `\` দিয়ে লাইন ভাঙা কাজ করে না। কমান্ডটি এক লাইনে লিখুন, অথবা Git Bash ব্যবহার করুন।

### D৭. সাধারণ সমস্যা ও সমাধান

| লক্ষণ / লগের বার্তা | কারণ | সমাধান |
|---|---|---|
| `HYBRID_MONGODB_URI is missing` | ভেরিয়েবল দেওয়া হয়নি | Render Environment-এ যোগ করে Save করুন |
| `must start with mongodb:// or mongodb+srv://` | URI ভুল ফরম্যাট | Atlas থেকে আবার কপি করুন |
| `still contains a placeholder` | `<db_password>` বা `USERNAME:PASSWORD` বদলানো হয়নি | আসল মান বসান, `<` `>` মুছুন |
| `not a valid MongoDB connection string` | পাসওয়ার্ডে `@ : / ? #` ইত্যাদি এনকোড করা নেই | A৭ দেখুন, বা সহজ পাসওয়ার্ড দিন |
| `MongoDB is not reachable` | Atlas Network Access-এ অনুমতি নেই, বা cluster বন্ধ | A৪ করুন (`0.0.0.0/0`), cluster চালু আছে কি দেখুন |
| `authentication failed` | ইউজারনেম/পাসওয়ার্ড ভুল, বা ইউজারের অনুমতি নেই | Atlas **Database Access**-এ পাসওয়ার্ড রিসেট করে URI আপডেট করুন |
| `HYBRID_DATABASE_NAME must start with 'hybrid'` | নাম নিয়ম মানে না | `hybrid_question_maker` দিন |
| `already contains ... collection(s) that do not belong` | ডাটাবেসে অন্য অ্যাপের ডেটা আছে | নতুন আলাদা ডাটাবেস নাম দিন |
| `HYBRID_SECRET_KEY ... at least 32 characters` | সিক্রেট ছোট বা নেই | C অংশ দেখে ৩২+ অক্ষরের মান দিন; দুটি সিক্রেট আলাদা রাখুন |
| `HYBRID_API_KEYS is required` / `entries must look like name:role:key` | চাবির ফরম্যাট ভুল | `নাম:admin বা user:৩২+অক্ষরের চাবি` |
| Build-এ `Dockerfile not found` | Root Directory / Dockerfile Path ভুল | B৪-র বিকল্প সারণি চেষ্টা করুন |
| Build-এ `verify-install: FAILED` | কোনো লাইব্রেরি বা engine বসেনি | লগে কোন লাইনে `FAIL` আছে দেখুন, সেটি জানিয়ে সাহায্য নিন |
| Readiness `503`, `engines.down` তালিকায় নাম | ওই engine সাড়া দিচ্ছে না | Logs দেখুন; মেমোরি কম হলে বড় প্ল্যান নিন |
| হঠাৎ রিস্টার্ট, লগে "out of memory" / exit 137 | মেমোরি শেষ | `HYBRID_MAX_JOBS=1` রাখুন, বড় প্ল্যান নিন |
| প্রথম রিকোয়েস্ট খুব ধীর | Free প্ল্যান ঘুমিয়ে ছিল | অপেক্ষা করুন বা Starter প্ল্যান নিন |
| জব `failed` এবং `interrupted` কোড | চলার সময় সার্ভার রিস্টার্ট হয়েছিল | জবটি retry করুন (`POST /api/v1/jobs/{id}/retry`) |
| ব্রাউজারে CORS ত্রুটি | Frontend-এর ঠিকানা অনুমোদিত নয় | `HYBRID_ALLOWED_ORIGINS`-এ হুবহু ঠিকানা দিন (শেষে `/` ছাড়া) |

> MongoDB-তে সংযোগ না হলে অ্যাপ ইচ্ছা করেই বন্ধ হয়ে যায় (প্রায় আধা মিনিট পুনঃচেষ্টার পর) এবং Render বারবার চালু করার চেষ্টা করে। লগে ভুলের কারণ ও hint দেখবেন, এভাবেই ঠিক না হওয়া পর্যন্ত "Ready" দেখানো হয় না।

---

## E. Security (নিরাপত্তা)

1. **MongoDB URI কখনো GitHub-এ commit করবেন না।** এতে পাসওয়ার্ড আছে।
2. **`.env` ফাইল GitHub-এ আপলোড করবেন না।** প্রজেক্টের `.gitignore` ও `.dockerignore` এটি বাদ দেয়, তবু নিজে `git status` দিয়ে দেখুন। শুধু `.env.example` (ফাঁকা বা নকল মানসহ) commit হবে।
3. সব secret শুধু **Render ড্যাশবোর্ডের Environment Variables**-এ রাখুন।
4. **Logs-এ secret প্রকাশ করবেন না।** অ্যাপ MongoDB URI বা পাসওয়ার্ড লগে লেখে না (আমি ভুল URI দিয়ে চালিয়ে যাচাই করেছি)। তবু লগ বা স্ক্রিনশট অন্যকে দেখানোর আগে Environment Variables-এর মান ঢেকে দিন।
5. কোনো secret ভুলে GitHub-এ চলে গেলে সঙ্গে সঙ্গে সেটি **বদলে ফেলুন** (Atlas-এ পাসওয়ার্ড রিসেট, নতুন API চাবি)। commit থেকে মুছলেই যথেষ্ট নয়।
6. Atlas-এ ইউজারকে শুধু `hybrid_question_maker` ডাটাবেসের `readWrite` অনুমতি দিন, শক্ত পাসওয়ার্ড রাখুন।
7. API চাবি প্রত্যেক ব্যবহারকারীকে আলাদা দিন, যাতে দরকারে একটি বাতিল করা যায়।

---

## ৮. Frontend নিয়ে তথ্য (hosting এখনো ঠিক হয়নি)

Frontend hosting এখনো নির্ধারিত নয়, তাই এখানে কোনো নির্দিষ্ট প্ল্যাটফর্ম ধরে নেওয়া হয়নি। যেকোনো static hosting-এ চলবে। জেনে রাখুন:

- `frontend/` ফোল্ডারে Node.js (২০ বা তার উপরে) লাগে। বানাতে: `npm ci` তারপর `npm run build`। ফলাফল `dist/` ফোল্ডারে।
- Backend-এর ঠিকানা জানাতে build-এর সময় `VITE_API_BASE_URL=https://আপনার-সার্ভিস.onrender.com` দিন (এটি গোপন তথ্য নয়), অথবা `frontend/public/config.json`-এ ঠিকানা বসান।
- Frontend হোস্ট হওয়ার পর তার ঠিকানা Render-এর `HYBRID_ALLOWED_ORIGINS`-এ যোগ করুন।
- ব্যবহারকারী পাতায় নিজের API চাবি লিখবে। চাবি শুধু ওই ট্যাবের সেশনে থাকে।

---

### দ্রুত চেকলিস্ট
- [ ] Atlas: Free cluster ✔ · Database User ✔ · Network Access ✔ · URI-তে আসল মান ✔
- [ ] GitHub-এ `.env` বা URI commit হয়নি ✔
- [ ] Render: Docker · Root Directory/Dockerfile Path ঠিক · Health Check `/api/v1/health`
- [ ] Environment Variables: `HYBRID_MONGODB_URI`, `HYBRID_DATABASE_NAME`, `HYBRID_ENV`, `HYBRID_SECRET_KEY`, `INTERNAL_API_SECRET`, `HYBRID_API_KEYS`
- [ ] Build লগে `verify-install: ALL CHECKS PASSED`
- [ ] `/api/v1/health` → 200 · `/api/v1/health/ready` → 200 `ready`
- [ ] একটি নমুনা জব `succeeded`

# Phase 2.2 — Chat Delivery Receipt Fix + নোটিফিকেশন Latency রিপোর্ট

## ১. সারসংক্ষেপ

| বিষয় | ফলাফল |
|---|---|
| এক-টিক (delivery receipt) bug | কারণ পাওয়া গেছে ও ঠিক করা হয়েছে (`static/js/chat.js`) |
| নতুন নোটিফিকেশনের প্রথম চেষ্টা | **আসল bug পাওয়া গেছে ও ঠিক করা হয়েছে** (Rust `claim()`), টেস্ট দিয়ে প্রমাণিত |
| Latency instrumentation | browser + Python + Rust, কোনো secret/মেসেজ-টেক্সট ছাড়া |
| DB/SQLite/attachment/VAPID/subscription | কোনো পরিবর্তন নেই |

## ২. Phase A — এক-টিক bug

**কারণ (`Engine.ack()`):**
1. `S.acked[...]` আর `S.tries[...]` request-এর *আগেই* সেট হতো।
2. `receipt-events` খালি `events` দিলে (SQLite তখনও state রাখেনি) function lock না ছেড়েই return করত — ওই মেসেজের জন্য এই page session-এ আর কখনো চেষ্টা হতো না।
3. প্রতিটি চেষ্টা `tries` খরচ করত; সীমা ৩ — সাময়িক network/Vercel/MongoDB ত্রুটিতে ৩ বারের পর চিরতরে বন্ধ।
4. `afterSend()`-এ `sent` lock ব্যর্থ হলেও আর কখনো ছাড়া হতো না।

**সমাধান (নতুন state machine):** প্রতিটি `action:messageId` জোড়া একটাই অবস্থায় থাকে:
- **done** — engine গ্রহণ করেছে; আর কখনো পাঠানো হয় না (অন্য tab-ও `localStorage` দিয়ে জানতে পারে)।
- **flight** — এখন request চলছে; একই জোড়ার দ্বিতীয় request শুরু হয় না।
- **wait** — এখনও শেষ হয়নি, নিজস্ব retry ঘড়ি সহ:
  - *empty* (SQLite এখনও state রাখেনি): ছোট, ক্রমে বাড়া বিরতি (২s→৩০s), **failure-budget খরচ করে না**।
  - *fail* (network, 5xx, 429 + `Retry-After`, MongoDB সাময়িক ত্রুটি): jitter সহ bounded exponential backoff (২s→৬০s)।
  - *expired* (event token মেয়াদোত্তীর্ণ): SQLite থেকে নতুন signed event নেওয়া হয়; status token expire (401) হলে নতুন token।
  - সীমা পার হলে জোড়াটি **parked** (স্বয়ংক্রিয় request বন্ধ — infinite loop নেই)। tab আবার visible হলে, `online` event এলে বা reconnect হলে (৫ সেকেন্ডের বেশি ফারাকে) আবার চেষ্টা শুরু হয়।
- **dead** — server স্থায়ীভাবে প্রত্যাখ্যান করেছে (`forbidden`/`invalid_event`/`conflict`): আর চেষ্টা নেই।

আরও:
- একটাই queue: `delivered` সবসময় `seen`-এর আগে যায়; `seen` সংরক্ষিত হলে নিচু `delivered` আর পাঠানো হয় না (Rust নিজেই `delivered_at` ভরে দেয়)।
- মিনিটে সর্বোচ্চ ৪০টি receipt request (budget)। page hidden/offline থাকলে retry থামে।
- Rust আগে থেকেই monotonic (`rank < নতুন rank` শর্তে upsert); browser-এ `noteRank` শুধু বাড়ে — তাই `seen` কখনো `delivered` হয় না।
- SQLite-ই একমাত্র সত্য: event token শুধু SQLite-এ সংরক্ষিত state-এর জন্যই দেওয়া হয় (Python অংশ অপরিবর্তিত)।
- `afterSend()`: `sent` ব্যর্থ হলে retry; push `enqueue` ব্যর্থ হলে সর্বোচ্চ ২ বার আবার (server idempotent, তাই duplicate নোটিফিকেশন হয় না)। নোটিফিকেশন ব্যর্থ হলেও মেসেজ পাঠানো আটকায় না।

## ৩. Phase B — পুরো pipeline যাচাই

যা সত্যিই চালানো হয়েছে: Python signed token → Rust receipt engine → **আসল MongoDB 8.3 server** (`mongod`) → `message_receipts` → batch। (`e2e` টেস্ট Python-এর বানানো আসল token ব্যবহার করে।) SQLite → event token নিয়মগুলো Python টেস্টে (খালি → delivered → seen, বারবার চাইলে নতুন `jti`, out-of-order)। double-tick UI jsdom-এ।

**যা পরীক্ষা করা যায়নি:** আসল browser/Android, আসল Vercel deployment, আসল PythonAnywhere, আসল push service।

**একটি পর্যবেক্ষণ (পরিবর্তন করিনি):** recipient যদি chat *list* দেখে (room খোলেনি), SQLite-এ `delivered` হয় (`chat_list`), কিন্তু chat list API-তে মেসেজ id নেই বলে engine-এ `delivered` event যায় না। sender তখনও SQLite poll দিয়ে ডবল টিক দেখে; room খুললে engine-ও পায়। এটা ঠিক করতে list API-তে `last_id` যোগ করতে হবে — চাইলে আলাদা কাজ হিসেবে করা যাবে।

## ৪. Phase C — Notification latency

**যাচাইকৃত bottleneck (কোড পড়ে + টেস্টে পুনরুৎপাদন):** `enqueue` handler নতুন job ঢুকিয়ে `run_due(..., Some(&ids))` ডাকত, কিন্তু `claim()` গোটা queue-র *সবচেয়ে পুরনো due* job নিত। সেটা নতুন job না হলে (যেমন কোনো পুরনো retry পড়ে আছে) job ফেরত রেখে loop **break** করত — ফলে নতুন নোটিফিকেশনের প্রথম চেষ্টা হতো না; অপেক্ষা করত পরের piggy-back/GitHub Actions (৫ মিনিট) পর্যন্ত। এখন `claim()` শুধু নতুন job id-গুলোর মধ্য থেকে নেয় (`_id: {$in: ids}`)। পুরনো job অক্ষত থাকে, attempt খরচ হয় না, পরে retry ঠিকই পাঠায়। টেস্ট `first_attempt_is_not_blocked_by_an_older_overdue_job` পুরনো কোডে **ব্যর্থ** (`(0,0)`), নতুন কোডে পাস।

**Instrumentation (৭টি সময়-বিন্দু):**

| # | ধাপ | কোথায় |
|---|---|---|
| 1 | মেসেজ PythonAnywhere-এ saved | Python log: `chat_push_trace stage=saved mid=… notify_ms=…` |
| 2 | `afterSend()` | browser trace `after_send` (`since_saved_ms`) |
| 3 | enqueue request শুরু | browser trace `enqueue_start` |
| 4 | Vercel Rust পেয়েছে | `chat_push_trace stage=received … since_issue_ms=… db_ready_ms=…` |
| 5 | MongoDB queue-তে ঢুকেছে | `stage=queued … enqueue_ms=…` |
| 6 | Web Push শুরু | `stage=push_start` |
| 7 | push service-এর উত্তর | `stage=push_response … outcome=… push_ms=…`; শেষে `stage=done` |

- Rust response-এ `timing_ms` (শুধু সংখ্যা) যোগ হয়েছে; browser তা `enqueue_done` trace-এ রাখে।
- Browser trace দেখতে: console-এ `localStorage.chatTrace="1"` দিন, পেজ রিলোড করুন; অথবা `window.__chatTrace` দেখুন।
- Log-এ কখনো JWT, VAPID key, Authorization header, endpoint, মেসেজের লেখা থাকে না (টেস্ট দিয়ে যাচাই)। Rust corr = event `jti`-র প্রথম ৮ অক্ষর; Python ও browser `mid` দিয়ে মেলানো যায়।

**আমি মাপতে পারিনি:** আসল Vercel cold start, MongoDB Atlas সংযোগ, FCM/Apple/Mozilla push service বা Android-এর power management-এর আসল সময় — এগুলো এই পরিবেশে নেই। তাই এগুলোকে "bottleneck" বলে দাবি করছি না। deploy-এর পর উপরের log থেকে দেখুন কোন ধাপে সময় যায়। **server-side optimization Android-এ তাৎক্ষণিক পৌঁছানোর নিশ্চয়তা দিতে পারে না** — push service ও ফোনের battery policy-র দেরি অনিবার্য।

যা রাখা হয়েছে: প্রথম চেষ্টা enqueue request-এর ভেতরেই; GitHub Actions শুধু retry; Python ও Rust কখনো একই push পাঠায় না (`CHAT_PUSH_SENDER`); auth/security অপরিবর্তিত; Mongo client আগে থেকেই warm instance-এ cache করা, index তৈরি instance-প্রতি একবার (তাই নতুন optimization লাগেনি)।

## ৫. পরিবর্তিত ফাইল (সম্পূর্ণ তালিকা)

পরিবর্তিত:
1. `static/js/chat.js` — ack state machine, retry, trace
2. `templates/base.html` — `chat.js?v=7` → `?v=8` (cache bust)
3. `backend/services/chat_service.py` — `chat_push_trace stage=saved` লগ
4. `chat-status-engine/rust-engine/src/notifications.rs` — `claim()` fix, trace, `timing_ms`
5. `chat-status-engine/tests/rust/notifications.rs` — নতুন টেস্ট

নতুন:
6. `tests/js/chat_ack.dom.test.js`
7. `tests/test_chat_ack_phase22.py`
8. `chat-status-engine/docs/PHASE_2_2_REPORT_BN.md` (এই ফাইল)

অপরিবর্তিত: SQLite chat storage/schema, attachment storage, Go presence engine, VAPID/subscription কোড, GitHub workflow, Hybrid Question Maker ও অন্য সব ফিচার।

## ৬. টেস্ট ফলাফল (শুধু যা সত্যিই চালানো হয়েছে)

| স্যুট | ফল |
|---|---|
| Python: পুরো `tests/` | **650 passed, 1 skipped, 4 failed** |
| — ৪টি failure | **আপলোড করা ZIP-এও একই ৪টি fail করে** (আমার পরিবর্তনের আগে থেকেই): `test_old_unused_add_questions_template_is_gone`, এবং PWA icon-এর ৩টি টেস্ট (`icon-192-maskable.png` ফাইল নেই)। অসম্পর্কিত, তাই ছুঁইনি। |
| Python: নতুন `test_chat_ack_phase22.py` | 7 passed (এর মধ্যে jsdom-এ ১৩টি browser চেক) |
| JS (jsdom): `chat_ack.dom.test.js` | 13 checks passed; **পুরনো `chat.js`-এ প্রথম টেস্ট ব্যর্থ** (SQLite একবার খালি দিলে আর কখনো জিজ্ঞেস করে না) |
| Rust (`cargo test`, আসল MongoDB) | 25 passed (নতুন ১টি সহ), 0 failed — Rust 1.92 |
| Rust e2e (Python-সই করা আসল token) | 2 passed |
| Go: `auth`, `config`, `httpx` | pass (Go কোড আমি পরিবর্তন করিনি) |
| Go: `presence`, `db` | **চালানো যায়নি** — এই পরিবেশে MongoDB Go driver ডাউনলোড করা যায় না |

কোনো টেস্ট আসল ব্রাউজার, Vercel, PythonAnywhere বা ফোনে চালানো হয়নি।

## ৭. `.env` পরিবর্তন

**কোনো বাধ্যতামূলক পরিবর্তন নেই।** `CHAT_PUSH_SENDER`, VAPID, `CHAT_STATUS_*`, `CHAT_NOTIFICATION_*` যেমন আছে তেমনই থাকবে। নতুন কোনো key যোগ হয়নি।

## ৮. Deploy নির্দেশনা

1. **PythonAnywhere:** নতুন ZIP-এর ফাইল (`static/js/chat.js`, `templates/base.html`, `backend/services/chat_service.py`) বসান → Web ট্যাবে **Reload**। ডাটাবেসে হাত দিতে হবে না। (লগ: Error log/Server log-এ `chat_push_trace stage=saved` দেখা যাবে — লগ লেভেল INFO হতে হবে।) ব্যবহারকারীরা একবার পেজ রিফ্রেশ করলেই নতুন `chat.js` (`?v=8`) পাবে।
2. **Vercel (chat-status-engine):** আপডেট করা `chat-status-engine/` GitHub-এ push করুন → Vercel স্বয়ংক্রিয় deploy। `Cargo.lock`/dependencies অপরিবর্তিত। deploy-এর পর একটি মেসেজ পাঠিয়ে Vercel Function logs-এ `chat_push_trace` লাইনগুলো দেখুন (`CHAT_PUSH_SENDER=rust` ও `CHAT_NOTIFICATION_ENABLED=true` থাকলে)।
3. **GitHub Actions:** কিছু বদলাতে হবে না (`notification-worker.yml` অপরিবর্তিত; এটি শুধু retry সহায়ক)। Secrets (`CHAT_ENGINE_URL`, `CHAT_WORKER_SECRET`) আগের মতোই।
4. rollback দরকার হলে: `chat.js`, `base.html` ও `notifications.rs` আগের সংস্করণে ফেরালেই হবে; কোনো data migration নেই।

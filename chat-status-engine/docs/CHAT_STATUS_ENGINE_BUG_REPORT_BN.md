# Chat Status Engine — বাগ-ফিক্স রিপোর্ট ও সীমাবদ্ধতা (বাংলা)

এই রিপোর্টের প্রতিটা "পরীক্ষার ফল" আমি এই sandbox-এ **সত্যিই চালিয়ে** পেয়েছি। যা চালাতে পারিনি তা শেষে "চালানো হয়নি" অংশে আলাদা করে লেখা আছে।

**পরীক্ষার পরিবেশ:** Python 3.12, Node + jsdom, Go 1.22.2, Rust 1.97, আসল **MongoDB 8.3** (conda-forge) এবং FerretDB 1.24 (MongoDB-সদৃশ emulator — শুধু cross-check)। Go-র লাইব্রেরি (mongo-driver 1.12.1, jwt 5.2.0) Ubuntu-র প্যাকেজ থেকে, কারণ এই sandbox-এ proxy.golang.org বন্ধ।

---

## ক. মূল Engine ZIP-এ পাওয়া যাচাইকৃত সমস্যা

| # | মূল সমস্যা | ফাইল | মূল কারণ | যা করা হয়েছে | পরীক্ষা |
|---|---|---|---|---|---|
| 1 | `api/rust/` ফোল্ডার **খালি**, অথচ `Cargo.toml`/`vercel.json` ৪টা ফাইল ধরে | `api/rust/*.rs` | ফাইলই ছিল না → Rust build হতো না | `receipts.rs`, `notifications.rs`, `worker.rs`, `health.rs` — সবই আসল হ্যান্ডলার (shared `lib` + পাতলা Vercel wrapper) | `cargo build` ✔ (৪টা bin) |
| 2 | `vercel.json` `@vercel/rust` ব্যবহার করত | `vercel.json` | ওই নামে কোনো builder নেই; `builds` ব্যবহার করলে zero-config বন্ধ হয় | Vercel-এর বর্তমান native Rust runtime (`vercel_runtime 2.x`, প্রতিটা handler `[[bin]]`) ও `rewrites`/`functions`/`crons` | Vercel ডকুমেন্টেশনের সাথে মিলিয়েছি; আসল Vercel-এ deploy **করিনি** |
| 3 | `mongodb` ক্রেটে অচল feature `tokio-runtime` | `Cargo.toml` | v3-এ ওই feature নেই | সরানো; `mongodb ~3.2.4` (কম Rust-সংস্করণ লাগে) পিন + `Cargo.lock` | build ✔ |
| 4 | Rust receipt-এর status তুলনা ভুল (`status` স্ট্রিং বনাম `$lt` সংখ্যা) → উন্নতি/অবনতি রোধ কাজ করত না | `rust-engine/src/receipts/mod.rs` | string field-এ number তুলনা | আলাদা `rank` (০/১/২); filter `rank < নতুন`; upsert-এ unique-index duplicate-key = "আগেই এই পর্যায়ে/তার উপরে" | `never_moves_backwards…`, `concurrent_events…` ✔ (আসল MongoDB, ৩ বার) |
| 5 | Receipt-এ `sender_id/recipient_id/conversation_id/actor` ব্রাউজারের অনুরোধ থেকে বিশ্বাস করা | `receipts/mod.rs`, handler | Event signed ছিল না | **Signed event token**: actor, message, conversation, sender, recipient, action, `jti` — সব Math Class-এর স্বাক্ষরে। `sent` শুধু লেখক, `delivered/seen` শুধু প্রাপক; read-only প্রত্যাখ্যাত; status-token ও event-token আলাদা type | `claims_enforce_who_may_do_what`, `http_events_flow…` ✔ |
| 6 | Duplicate receipt, unique index নেই | `receipts` | index ছিল না | `uq_message` unique + `ix_sender_conv`, `ix_recipient_conv` | ✔ (এক message = ঠিক ১টা doc) |
| 7 | মেসেজ/কনভার্সেশন-সম্পর্ক বদলে ফেলা যেত | `receipts` | বিদ্যমান record মিলিয়ে দেখা হতো না | বিদ্যমান record-এর conversation/sender/recipient না মিললে `conflict` | `mismatched_conversation_or_people_is_a_conflict` ✔ |
| 8 | নোটিফিকেশন worker-এ `let success = true;` (কিছু না পাঠিয়েই "sent") | `rust-engine/src/notifications/mod.rs` | placeholder | আসল Web Push: RFC 8291 এনক্রিপশন + RFC 8292 VAPID (ES256) + HTTPS POST; "sent" শুধু 2xx পেলে | RFC 8291 test-vector, decrypt round-trip, VAPID signature যাচাই, লোকাল mock push সার্ভারে আসল রিকোয়েস্ট ✔ |
| 9 | কিউ অসম্পূর্ণ: আসল পাঠানো ও `device_subscriptions` ব্যবহার নেই, claim ছিল "find + শর্তসহ update" (দুই ধাপ), একই (job, attempt) দুবার পাঠানো ঠেকানোর ব্যবস্থা নেই, ইতিহাস/cleanup/TTL পুরো নয় | `notifications` | — | `find_one_and_update` claim (stale হলে পুনরুদ্ধার) + **(job, attempt) unique reservation** + exponential backoff + `Retry-After` + সর্বোচ্চ ৮ চেষ্টা + ৩ দিনের TTL + cleanup + `notification_attempts` + ৪০৪/৪১০ হলে subscription বন্ধ + worker secret (constant-time) | ১৫টি টেস্ট ✔ (আসল MongoDB-তে ৪ concurrent worker, ১০ job → ঠিক ১০টা push) |
| 10 | Go: `api/go/presence.go` ও `health.go` একই ডিরেক্টরি/package, একই নামের ফাংশন | `api/go/*.go` | redeclaration | আলাদা ডিরেক্টরি; সব লজিক `go-engine/` package-এ | `go vet` ✔ |
| 11 | Go: যেকোনো token-ধারী যেকোনো `student_id` জিজ্ঞেস করতে পারত (enumeration) | `presence/service.go`, `api/go/presence.go` | peer-যাচাই ছিল না | token-এ `peers` (যাদের সাথে চ্যাট আছে) — বাইরের সবার উত্তর "not visible", প্রাইভেট ছাত্রের উত্তরের হুবহু একই | `TestPrivacyAndEnumeration` ✔ |
| 12 | Go: প্রাইভেসি ব্রাউজারের পাঠানো (`POST /privacy`) → Math Class-এর setting-এর সাথে সংঘাত | `presence/service.go` | client-সরবরাহিত পতাকা | `/privacy` endpoint **মুছে ফেলা**; Math Class-এর `chat_show_last_seen` signed token-এর `pls` দাবিতে আসে | e2e (Python-সাইন করা token) ✔ |
| 13 | Go: token `?token=` query string-এও গ্রহণ | `auth/jwt.go` | — | শুধু `Authorization: Bearer`; HS256, issuer/audience কঠোর, `exp` বাধ্যতামূলক, typ যাচাই, ছোট leeway | `TestTokenInQueryStringIsIgnored`, `TestNoExpiryHS512AndNoneAreRejected` ✔ |
| 14 | Go: CORS `*` গ্রহণ + `Allow-Credentials: true` | `api/go/presence.go` | allow-list ঢিলা | exact allow-list, `*` কনফিগেই অগ্রহণযোগ্য, credentials header কখনো নেই (Bearer, cookie নয়), অনুমতি-বহির্ভূত origin = 403 | `TestAuthFailuresAndCORS` ✔ |
| 15 | Go: `Enabled` ডিফল্ট `true`, কনফিগ যাচাই নেই | `config/config.go` | — | ডিফল্ট `false`; সব ভেরিয়েবল range-সহ যাচাই; secret ≥৩২; ভুল হলে ৫০৩ `misconfigured` (মান ছাপা হয় না) | `config_test.go` (৬টি) ✔ |
| 16 | Go: online হিসাব শুধু `expires_at`-নির্ভর — `OnlineWindow` কনফিগ কোথাও ব্যবহৃত নয়, তাই heartbeat বন্ধ হওয়ার পরেও পুরো connection-TTL (১২০ সেকেন্ড) পর্যন্ত "online" দেখাত; connection id অযাচাইকৃত ও সংখ্যায় সীমাহীন; last seen পেছাতে পারত; `$setOnInsert`-এ filter-এর ফিল্ডই আবার | `presence/service.go` | — | online = `last_heartbeat` window-এর ভিতরে **এবং** `expires_at` ভবিষ্যতে; id-র ফরম্যাট যাচাই; ইউজার-প্রতি সর্বোচ্চ ১০ connection; last seen `$max` (পেছায় না); disconnect আগের মতোই শুধু ওই connection বন্ধ করে + last seen আপডেট করে | `TestHeartbeatMakes…`, `TestMultipleDevices…`, `TestLastSeenNeverMovesBack…`, `TestConnectionLimit…` ✔ |
| 17 | Go: প্রতি রিকোয়েস্টে index তৈরি; একবার connect ব্যর্থ হলে instance জুড়ে আটকে থাকা (`sync.Once`) | `db/mongo.go`, handler | — | instance-প্রতি একবার index; ব্যর্থ connect cache হয় না; TTL index শুধু অস্থায়ী রেকর্ডে | ✔ |
| 18 | Rate limit, body-size সীমা, নিরাপদ error নেই | handlers | — | per-student token-bucket (Go+Rust), unauthenticated-এর জন্য IP-ভিত্তিক, body সীমা (413), নির্দিষ্ট error কোড (internal তথ্য নেই) | `TestRateLimitPerStudent`, `…BodyLimit` ✔ |
| 19 | Python token মডিউলে event token message/conversation/sender/recipient-এ বাঁধা নয়, `jti` নেই, peers/প্রাইভেসি নেই | `backend/services/chat_status_token.py` | — | নতুন মডিউল (কোনো নতুন লাইব্রেরি ছাড়াই HS256) | `tests/test_chat_status_engine.py` ✔ |

## খ. Math Class-এর ইন্টিগ্রেশনে পাওয়া/ঠিক করা সমস্যা

| # | সমস্যা | ফাইল | কারণ | সমাধান | পরীক্ষা |
|---|---|---|---|---|---|
| 20 | **লাল Seen টিক নীল হয়ে যেত** | `static/css/chat.css` | `.msg.mine .tick.seen { color:#a8d8ff }` ও `.tick.seen { color:#2f80ed }` পরে এসে লালকে ওভাররাইড করত | সব সংঘর্ষী rule এক জায়গায়: sent/delivered = ধূসর, seen = লাল (`#e5252a`; নীল বাবলের ভেতরে `#ff3b30` + হালকা সাদা ধার)। JS মন্তব্য ঠিক করা | CSS cascade টেস্ট + jsdom: `.tick.seen` ও ১টি/২টি path ✔ |
| 21 | **CSP `connect-src` Vercel origin আটকে দিত** (ব্রাউজার সব Engine কল ব্লক করত) | `backend/middleware/security.py` | শুধু `'self'` + email-sender + hybrid | Engine চালু থাকলে **শুধু** ওই একটা origin যোগ | `test_14_csp…` ✔; সত্যিকারের সার্ভার চালিয়ে দেখেছি |
| 22 | Engine বন্ধ/ভুল কনফিগে সাইট ভাঙার ঝুঁকি | `backend/config.py` | — | ভুল থাকলে শুধু Engine বন্ধ + স্পষ্ট log; চ্যাট চলতে থাকে | `test_01_config_validation…` ✔ |
| 23 | Math Class-এর Last Seen প্রাইভেসি ব্রাউজারে জানার উপায় ছিল না | `chat_service._peer_state` | `null` মানে "কখনো দেখেনি" না "লুকানো" বোঝা যেত না | additive `shared` ক্ষেত্র; Engine-এর তথ্য শুধু `shared≠false` হলে যোগ হয় | jsdom: প্রাইভেট peer কখনো online দেখায় না ✔ |
| 24 | Read-only view-as-এ Engine লেখা | route + token | — | token `ro`; Engine সব লেখা প্রত্যাখ্যান; ব্রাউজার heartbeat/receipt পাঠায়ই না | Go/Rust/Python/jsdom চারটাতেই ✔ |
| 25 | দুই push-sender থেকে ডুপ্লিকেট ঝুঁকি | `chat_service._send` | — | `CHAT_PUSH_SENDER` (ডিফল্ট `python`); `rust` হলে Python `push=False`, আর recipient-এর `notif_push/notif_chat` বন্ধ থাকলে notify token-ই নেই | `test_10`, `test_11`, `test_12` ✔ |

## গ. টেস্ট ফলাফল (সংখ্যা সত্যিকারের রান থেকে)

| স্তর | ফল |
|---|---|
| Math Class পুরো `pytest` | **576 passed, 1 skipped, 1 failed** — ব্যর্থ টেস্ট `test_exam_stage56::test_old_unused_add_questions_template_is_gone` আমার পরিবর্তনের **আগেও** একইভাবে ব্যর্থ (আপলোড করা ZIP-এ `templates/teacher/add_questions.html` ফাইলটা এখনো আছে; আমি ছুঁইনি) |
| নতুন Python টেস্ট `tests/test_chat_status_engine.py` | ১৭টি + ১টি fixture-জেনারেটর, সব ✔ |
| jsdom: নতুন `chat_engine.dom.test.js` | ১৪টি দৃশ্য ✔ (Engine বন্ধ / চালু / presence merge / প্রাইভেসি / লাল টিক / পেছনে না যাওয়া / token expiry+renew / Engine ডাউন / read-only / tab-close) + পুরোনো `chat.dom.test.js` ✔ |
| Go (আসল MongoDB 8.3, ৩ বার) | config ৬, auth ৫, httpx ১, presence integration ৮, **Python-সাইন করা token দিয়ে HTTP e2e** ১, health ১ — সব ✔ |
| Rust (আসল MongoDB 8.3, ৩ বার) | receipts ৬, notifications+web-push ১৫, e2e ২ (Python-সাইন করা token + health), health_down ১ — সব ✔; ৪টা Vercel ফাংশন বিল্ড ✔ |
| একটাই চালানো সার্ভার | `Flask` স্টার্ট ✔, `/` = 200, অনামী `/api/chat/status-token` = 401 |
| Hybrid Question Maker | `git diff`-এ **০** পরিবর্তন; `ANNOUNCEMENT_PUSH_TTL_SECONDS` = 259200 অপরিবর্তিত; `push_service.py`/`push_validation.py`/`m024_push_outbox.py` অপরিবর্তিত (দরকার পড়েনি) |

### আপনার ২৪ দফা তালিকার সাথে মিল
1–6 (সার্ভার, লগইন, চ্যাট, মেসেজ, পাঠানো, অ্যাটাচমেন্ট) — বিদ্যমান টেস্ট সুইটে ✔; 7 (health) ✔ Go+Rust; 8 (MongoDB সংযোগ) ✔ আসল MongoDB; 9–10 ✔; 11–14 ✔ (heartbeat, online/offline, last seen প্রাইভেসি, একাধিক ডিভাইস); 15–18 ✔ (Sent/Delivered/Seen লাল/পিছনে যায় না); 19 ✔ (expiry+renew jsdom-এ, expiry Go/Rust-এ); 20 ✔; 21 ✔ (duplicate job হয় না); 22 ✔ (retry কেবল worker/piggyback চালালে — নিচে); 23 ✔ (Engine ডাউন simulate করা); 24 ✔।

## ঘ. বাকি সীমাবদ্ধতা (খোলাখুলি)

**চালানো হয়নি / যাচাই হয়নি**
1. **আসল Vercel deploy** — Go/Rust runtime-এর বিল্ড, `vercel.json` rewrite-এ মূল path সংরক্ষণ, Cron — কিছুই Vercel-এ চালাইনি। প্রথম deploy-তে ছোটখাটো সমন্বয় লাগতে পারে। Vercel-এর Rust runtime এখনো **Beta**।
2. **`go.sum`** বানাতে পারিনি (sandbox-এ Go proxy বন্ধ)। deploy-এর আগে একবার `go mod tidy` চালান (গাইডে আছে)। Go কোড স্থানীয়ভাবে GOPATH-মোডে নতুন সংস্করণের পরিবর্তে (mongo-driver 1.12.1, jwt 5.2.0) টেস্ট হয়েছে; `go.mod`-এ পিন করা সংস্করণ (1.17.1, 5.2.1) ব্যবহৃত API একই, তবুও যাচাই করা হয়নি।
3. **MongoDB Atlas** — আসল Atlas-এ চালাইনি (আসল mongod 8.3 লোকালে)। Atlas Network Access/TLS আপনার কাজ।
4. **আসল Push সার্ভিস (FCM/Mozilla/Apple)** — Web Push-এর ক্রিপ্টো RFC test-vector-এ মিলেছে ও mock সার্ভারে HTTP অনুরোধ যাচাই হয়েছে, কিন্তু আসল সার্ভিস কখনো ডাকিনি। তাই ডিফল্ট **বন্ধ**; চালু করলে নিজে দুটো ফোনে পরীক্ষা করুন।
5. **আসল ব্রাউজার/মোবাইল/service-worker** — শুধু jsdom। আসল ফোনে টিকের রঙ ও layout চোখে দেখুন।
6. **GitHub Actions worker workflow** — লিখেছি, চালাইনি।
7. **PythonAnywhere-এ আসল deploy** — চালাইনি।

**নকশাগত সীমা**
8. **Hobby Cron দিনে ১ বার** (±৫৯ মিনিট) — তাই নিজে নিজে ঘন ঘন retry-র নিশ্চয়তা নেই; piggyback (নতুন নোটিফিকেশন আসার সময়) + ঐচ্ছিক বাইরের scheduler দরকার।
9. **Rate limit instance-প্রতি** (Vercel-এ অনেক instance চলতে পারে); আসল রক্ষা হলো ছোট token-মেয়াদ + ইউজার-প্রতি সীমা।
10. **প্রাইভেসি দেরি:** কেউ Last Seen বন্ধ করলে Engine পায় সর্বোচ্চ ~৫ মিনিটে; তবে ব্রাউজার Math Class-এর `shared` পতাকা আগে মানে।
11. **Peers সর্বোচ্চ ৩০০** (token ছোট রাখতে); আরও চ্যাট থাকলে বাকিদের Engine-presence দেখা যাবে না (Math Class-এর নিজস্ব পথ তবু কাজ করবে)।
12. **Engine-এর "Delivered" রেকর্ড** হয় যখন প্রাপক চ্যাট ঘরটা খোলে; তার আগে প্রেরক ✓✓ ধূসর **SQLite** (প্রাপকের ব্যাকগ্রাউন্ড polling) থেকে দেখে। দুটোই একই তথ্য, কিন্তু MongoDB-র Delivered কিছু দেরিতে।
13. **Rust নোটিফিকেশন মোডে** Vercel ডাউন থাকলে ফোন-push যায় না (ডুপ্লিকেট এড়াতে Python fallback রাখিনি)। প্রাপককে একবার সাইট খুলতে হয় যাতে তার subscription Vercel-এ নিবন্ধিত হয়।
14. **MongoDB-র `message_receipts`/`user_presence` স্থায়ী** — মোছার retention নীতি নেই (আপনার নির্দেশ অনুযায়ী); দীর্ঘমেয়াদে হাতে পরিষ্কার করতে হবে।
15. **Vercel Hobby-র মাসিক কল-সীমা** — গাইডের §৭-এর অনুমান আমার হিসাব, মাপা নয়।
16. FerretDB-তে (emulator) concurrency-তে atomic দাবিগুলো ভাঙে — এজন্য সব concurrency টেস্ট আসল MongoDB-তে চালানো হয়েছে। প্রোডাকশনে Atlas (আসল MongoDB) ব্যবহার করুন, FerretDB নয়।

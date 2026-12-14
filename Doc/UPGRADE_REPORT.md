# Arnab Math Class – Student Site Upgrade Report (Dec 2026)

পুরো আপগ্রেডের চূড়ান্ত রিপোর্ট। কোনো ফিচার "সম্পূর্ণ" লেখা হয়নি যদি তা আংশিক হয়ে থাকে – সীমাবদ্ধতাগুলো §9-এ আলাদা করে লেখা আছে।

## ১. টেস্ট ফলাফল (সত্যিই চালানো হয়েছে)

| | সংখ্যা |
|---|---|
| আপগ্রেডের আগে (আপলোড করা প্রজেক্ট) | ৩৯৬ টেস্ট, ৩৯৫ পাস, ১ ফেল (`add_questions.html` অব্যবহৃত টেমপ্লেট থেকে গিয়েছিল) |
| আপগ্রেডের পর – পুরো suite | **৫৪৮ টেস্ট, ৫৪৮ পাস, ০ ফেল, ০ skip** |
| নতুন যোগ করা Python টেস্ট | ১৫২ (১০টি ফাইল) |
| নতুন JS টেস্ট (Node + jsdom) | ৪টি ফাইল – equation library, equation editor DOM, chat screen DOM, AI widget DOM |
| Real-browser (Chromium) layout টেস্ট | ৬টি, ৩২০×৫৬৮ / ৩৬০×৬৪০ / ৪১২×৯১৫ |

পুরো suite CPU-load দিয়েও চালিয়ে দেখা হয়েছে (সব পাস)। একটি intermittent ফেল ধরা পড়েছিল (চ্যাট DOM টেস্টে নির্দিষ্ট সময় অপেক্ষা), সেটি ঠিক করে polling-ভিত্তিক করা হয়েছে।

## ২. নতুন ও উন্নত ফিচার

**Part 1 – Profile:** স্টুডেন্ট শুধু মোবাইল, bio (≤৩০০ অক্ষর), ছবি বদলাতে পারে; নাম নয় (request-এ `name` পাঠালেও server উপেক্ষা করে)। শিক্ষক প্রতি স্টুডেন্টে "Editing Enabled/Disabled" দিতে পারেন (Edit পেজে + তালিকায় quick বাটন) – **backend-এ enforce করা**। শিক্ষক সব তথ্য (নাম, মোবাইল, bio, ছবি) বদলাতে পারেন। ছবির সীমা ১০ MB, শুধু JPEG/PNG/WebP, magic-byte যাচাই, পুরোনো ছবি Cloudinary থেকে মোছা (ব্যর্থ হলে retry queue)।

**Part 2 – Password:** শিক্ষক OTP ছাড়া যেকোনো স্টুডেন্টের পাসওয়ার্ড রিসেট করেন; শক্তিশালী পাসওয়ার্ড বাধ্যতামূলক; শুধু hash সংরক্ষণ; সব ডিভাইসে লগআউট; `audit_log`-এ রেকর্ড (পাসওয়ার্ড ছাড়া); শিক্ষকের নতুন **Audit Log** পেজ।

**Part 3 – Settings Centre:** ১০টি সেকশন (Account, Profile privacy, Chat privacy, Notifications, AI, Language, Appearance, Password & security, Profile-editing status, Storage). সব সেটিং server-এ validated ও সংরক্ষিত, লগইনের পর লোড হয়, এবং **সত্যিই কাজ করে**: থিম/ফন্ট সাইজ, AI উত্তরের ভাষা/স্টাইল/ডিফল্ট AI/আগের চ্যাট মনে রাখা, chat/doubt নোটিফিকেশন ও push, online/last-seen/ছবি লুকানো, data-saver, পাসওয়ার্ড বদল, সব ডিভাইস থেকে লগআউট।

**Part 4 – AI:** `MAX_RESULTS=6` / `MAX_WRONG_ITEMS=8` সীমা তুলে দেওয়া হয়েছে। এখন DB থেকে **সব** result, সব submitted attempt-এর ভুল উত্তর, ট্রেন্ড, subject-wise উন্নতি, বারবার ভুল প্রশ্ন, doubt + শিক্ষকের উত্তর, attendance, notes-এর শিরোনাম, আগের AI চ্যাট পড়া হয় এবং **character budget** (`AI_CONTEXT_CHARS`, ডিফল্ট ১২০০০) অনুযায়ী সাজানো হয়; পুরোনো তথ্য ভাঁজ করা হয়, আর প্রশ্নের সাথে মেলা পুরোনো ভুল/doubt/চ্যাট কীওয়ার্ড দিয়ে খুঁজে আনা হয় (on-demand retrieval)। সব provider একই prompt ও একই DB-history পায় (provider বদলালেও চ্যাট থামে না, message ডুপ্লিকেট হয় না)। Bengali-first নীতি, নাম হুবহু (`«…»`, কাটা/অনুবাদ হয় না), স্টুডেন্টের লেখা = untrusted data। চ্যাট ম্যানেজমেন্ট: search, rename, delete (soft), continue, provider switch। শিক্ষকের AI chat review অপরিবর্তিত (মুছে ফেলা চ্যাটও দেখেন)।

**Part 5 – Equation editor:** `mathlib.js` (symbol library: fraction, power, root, integral, sum, limit, Greek, matrix, bracket, inequality, degree, log, trig, sub/superscript) + `mathpad.js` (mobile bottom-sheet, fraction builder, matrix builder, live KaTeX preview, বসানো/সম্পাদনা, Alt+M, Ctrl+Enter, Esc)। AI widget, doubt form ও শিক্ষকের উত্তর বাক্সে। সমীকরণ plain LaTeX (`$…$`, `$$…$$`) হিসেবে সংরক্ষিত – পুরোনো বার্তা খুললে আবার render হয়; চ্যাটে সমীকরণে ট্যাপ করলে এডিটরে খোলে।

**Part 6 – AI widget UI:** নতুন header (পুরো "AI Assistant" নাম, ছোট AI-selector, history/new/minimise/close বাটন), বড় মডেল-বাটনের সারি বাদ, theme-aware (dark mode ঠিক), কীবোর্ড-সচেতন (visualViewport), স্থির input row, auto-grow, inline SVG আইকন (icon font না এলেও দেখা যায়)। সতর্কবার্তা সম্পূর্ণ সরানো, কিছু দিয়ে প্রতিস্থাপন করা হয়নি।

**Part 7 – Chat:** Sent / Delivered / Seen ticks সত্যিকারের ঘটনা থেকে (CSS-only নয়); reply (quote + jump), edit (history সংরক্ষিত), delete for me, delete for everyone, ছবি ও ফাইল শেয়ার, timestamps, unread counter, typing, online, last seen (privacy সহ), প্রোফাইল ছবি, notification (নতুন বার্তা/request/reply; প্রতি চ্যাটে একটি bell-entry, retry-তে ডুপ্লিকেট নয়; settings মানা হয়)।

**Part 8 – Cloudinary:** সব user-uploaded ছবি Cloudinary-তে (profile, chat, doubt, question bank/studio)। নতুন: স্টুডেন্ট স্থায়ীভাবে মুছলে তার সব ছবি/ফাইল মোছা; chat message delete-এ ছবি/ফাইল মোছা; ব্যর্থ মোছা retry queue-তে; **orphan scan** (শুধু ২৪ ঘণ্টার পুরোনো, DB-তে নেই এমন ছবি); শিক্ষকের **Storage & Images** পেজ (সংখ্যা, retry, orphan scan/delete)।

**Part 9–10:** ৪টি additive migration, সম্পূর্ণ data-preservation টেস্ট, security sweep।

## ৩. নতুন ফাইল (৩২টি)

Backend: `backend/db/m020_profile_permissions.py`, `m021_ai_chat_management.py`, `m022_student_settings.py`, `m023_chat_features.py`, `backend/routes/web/settings.py`, `backend/routes/teacher/media.py`, `backend/services/profile_service.py`, `settings_service.py`, `chat_files.py`
Frontend: `templates/teacher/audit_log.html`, `static/js/mathlib.js`, `static/js/mathpad.js`, `static/css/mathpad.css`, `static/css/settings.css`, `templates/teacher/media.html`, `templates/teacher/audit_log.html`
Other: `UPGRADE_REPORT.md`, `tests/README_TESTS.md`, `uploads/chat/.gitkeep`
Tests: `tests/test_profile_stage1.py`, `test_ai_stage2.py`, `test_settings_stage3.py`, `test_math_stage4.py`, `test_chat_stage5.py`, `test_cloudinary_stage6.py`, `test_ai_widget_stage6.py`, `test_mobile_layout_stage6.py`, `test_security_stage7.py`, `test_migrations_upgrade.py`, `tests/js/*.test.js` (৪টি)

## ৪. পরিবর্তিত ফাইল (৩৩টি)

`backend/ai/context.py`, `backend/bootstrap.py`, `backend/db/migrations.py`, `backend/middleware/context.py`, `backend/routes/api/ai_api.py`, `backend/routes/teacher/question_bank.py`, `backend/routes/teacher/students.py`, `backend/routes/web/chat.py`, `doubts.py`, `student.py`, `backend/services/chat_service.py`, `image_service.py`, `image_store.py`, `notification_service.py`, `static/css/ai-widget.css`, `app.css`, `chat.css`, `static/js/ai-widget.js`, `chat.js`, `doubts.js`, `ui.js`, `static/sw.js` (cache v10→v11), `templates/base.html`, `student/chat.html`, `doubt_form.html`, `settings.html`, `student_profile.html`, `teacher/doubt_detail.html`, `edit_student.html`, `students_list.html`, `.gitignore`, `tests/test_backend.py`, `tests/test_ui_v2.py` (পুরোনো টেস্ট নতুন নকশার সাথে মিলিয়ে)।

**মুছে ফেলা: ১টি** – `templates/teacher/add_questions.html` (কোথাও render হত না; একটি বিদ্যমান টেস্ট নিজেই বলছিল ফাইলটি থাকার কথা নয়)।

## ৫. Database migration

সব additive, idempotent; runner আগে স্বয়ংক্রিয় backup নেয়, প্রতিটি migration transaction-এ চলে, ব্যর্থ হলে rollback। কোনো টেবিল/কলাম মোছা বা বদলানো হয়নি।

| ID | কী যোগ হয় |
|---|---|
| 020_profile_permissions | `students.bio`, `profile_edit_enabled` (ডিফল্ট 1), `profile_updated_at`; `audit_log` |
| 021_ai_chat_management | `ai_conversations.deleted_at` + index |
| 022_student_settings | `student_settings` টেবিল |
| 023_chat_features | `chat_messages`-এ `kind, reply_to_id, edited_at, attachment_*`; `chat_message_edits`; `chat_message_hidden` |

যাচাই: ০১৯-অবস্থার ডেটাবেসে বাস্তবসদৃশ ডেটা বসিয়ে আপগ্রেড → প্রতিটি পুরোনো সারি অপরিবর্তিত, password hash অক্ষত, FK/integrity ঠিক, আবার চালালে কিছু বদলায় না, জোর করে ব্যর্থ করালে পুরোপুরি rollback ও পরে আবার চালানো যায়।

## ৬. Security পরীক্ষা

নতুন সব route (২৪টি) : লগইন ছাড়া ঢোকা যায় না; স্টুডেন্ট শিক্ষকের route-এ বা শিক্ষক স্টুডেন্টের route-এ যেতে পারে না; CSRF ছাড়া কোনো পরিবর্তন হয় না; অন্য স্টুডেন্টের id ফর্মে পাঠিয়ে তার ডেটা বদলানো যায় না; SQL/script payload নিষ্ক্রিয়; কোনো টেবিলে বা পেজে plain-text পাসওয়ার্ড নেই; পাসওয়ার্ড-বদল rate-limited; আপলোডে নকল/ক্ষতিকর ফাইল (php, svg, html, exe, ভাঙা PDF/docx, path traversal) বাতিল; চ্যাট ফাইল শুধু attachment হিসেবে ও `sandbox` CSP-সহ; AI prompt-এ hash/secret/email/অন্যের ডেটা নেই; Cloudinary secret কোনো পেজে নেই।

## ৭. Deployment (PythonAnywhere)

1. `database.db` ও `.env` রেখে বাকি ফাইল প্রতিস্থাপন করুন (`uploads/chat/` ফোল্ডার নিজে তৈরি হয়; লেখার অনুমতি থাকতে হবে)।
2. Web tab → **Reload**। প্রথম চালুতে migration ০২০–০২৩ স্বয়ংক্রিয়ভাবে চলে এবং `backups/`-এ ব্যাকআপ নেয়। কোনো `pip install` লাগে না।
3. লগে `Migration … applied` দেখুন; কিছু ভুল হলে `python -m backend.db.migrations rollback 023_chat_features` (০২০–০২৩ নিরাপদে rollback করা যায়) বা ব্যাকআপ থেকে ফেরত যান।
4. ফোনে নতুন JS/CSS পেতে service worker নিজে `math-class-v11` ক্যাশে বদলে নেয়।
5. (ঐচ্ছিক, সপ্তাহে একবার) `python -m backend.services.image_service` – ব্যর্থ মোছা আবার চেষ্টা; `… image_service orphans` – orphan তালিকা (`--delete` দিলে মোছে), অথবা শিক্ষকের **Storage & Images** পেজ থেকে।

## ৮. Environment variable

নতুন বাধ্যতামূলক কিছু নেই। ঐচ্ছিক: `AI_CONTEXT_CHARS` (ডিফল্ট 12000), `AI_HISTORY_CHARS` (ডিফল্ট 12000)। Cloudinary (`CLOUDINARY_*`) ও Web-Push (`VAPID_*`) আগের মতোই।

## ৯. যা সম্পূর্ণ নয় / সীমাবদ্ধতা (সৎভাবে)

1. **Chat real-time নয়, polling-ভিত্তিক** (≈২.৫ সেকেন্ড অন্তর), WebSocket নয় – বিদ্যমান আর্কিটেকচার ও PythonAnywhere free plan অনুযায়ী। Ticks/typing/online এই ব্যবধানেই হালনাগাদ হয়।
2. **Browser push-এর আসল ডেলিভারি এখানে পরীক্ষা করা যায়নি** (VAPID কী ছাড়া সার্ভার push বন্ধ)। যাচাই হয়েছে: কখন push পাঠানো/আটকানো হয়, ডুপ্লিকেট হয় না, settings মানা হয়। VAPID কী বসালে প্রকৃত ফোনে একবার চেষ্টা করে দেখুন।
3. **চ্যাটের ডকুমেন্ট (PDF/Word/Excel…) Cloudinary-তে নয়, সার্ভারের private ফোল্ডারে।** কারণ: Cloudinary নতুন অ্যাকাউন্টে PDF/ZIP delivery ডিফল্টে বন্ধ রাখে, আর public লিংকে access control থাকে না। এখানে শুধু চ্যাটের দুজনই ডাউনলোড করতে পারেন। **ছবি** সব Cloudinary-তে।
4. **Notes/Study material image ও AI image attachment** – অ্যাপে এই ফিচারগুলো নেই (notes শুধু PDF; AI শুধু টেক্সট), তাই migrate করার কিছু ছিল না, নতুনও বানানো হয়নি।
5. **"Weak chapters":** টেস্টের প্রশ্নে chapter ট্যাগ নেই। AI test-এর শিরোনাম/subject ও doubt-এর chapter থেকে অনুমান করে এবং prompt-এ বলা আছে chapter বানিয়ে না বলতে।
6. **Language settings** = AI উত্তরের ভাষা (বাংলা ডিফল্ট / English)। সাইটের মেনু শুধু ইংরেজিতে; UI অনুবাদ করা হয়নি।
7. **OpenAI অ্যাকাউন্টে থাকা আগের কথোপকথন** আমাদের DB-তে না থাকলে অন্য provider পড়তে পারে না – আমদানি করা হয়নি, দাবিও করা হচ্ছে না। শুধু আমাদের DB-র হিস্ট্রি সব provider-এর জন্য এক।
8. **AI চ্যাট "Delete" = soft delete:** স্টুডেন্টের তালিকা ও AI-র স্মৃতি থেকে সরে যায়, কিন্তু শিক্ষকের review ও ডেটা সংরক্ষণের নিয়মে সারি থেকে যায়। doubt-এর সাথে যুক্ত চ্যাট মোছা যায় না (doubt মুছলেই যায়)।
9. **Edit history** শুধু বার্তার লেখক API-তে দেখতে পারেন (UI-তে "edited" লেবেল আছে, ইতিহাস দেখার বাটন নেই)। delete-for-everyone করলে ইতিহাসও মুছে যায়।
10. **KaTeX-এর আসল rendering** ব্রাউজারে CDN থেকে আসে; টেস্টে KaTeX নকল (stub) ছিল, আর layout টেস্টে CDN ব্লক। অফলাইনে এডিটর raw LaTeX দেখায়।
11. **আসল Android কীবোর্ডে** আচরণ পরীক্ষা করা যায়নি; visualViewport-ভিত্তিক যুক্তি stub দিয়ে ও Chromium-এর ছোট স্ক্রিনে যাচাই হয়েছে। কিছু ডিভাইসে আলাদা আচরণ দেখলে জানান।
12. টেস্টের জন্য ঐচ্ছিক টুল: `node`, `npm install jsdom`, `pip install playwright && playwright install chromium`। না থাকলে সংশ্লিষ্ট টেস্ট skip হয় (এই রানে কোনোটাই skip হয়নি)।

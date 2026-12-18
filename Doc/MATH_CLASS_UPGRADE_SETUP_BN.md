# Unpredictable Class আপগ্রেড — সেটআপ গাইড

## ১. ডিপ্লয় (PythonAnywhere)
1. আগে `database.db`, `uploads/` আর `.env`-এর backup নাও।
2. `math-class-upgrade-changes.zip` প্রজেক্ট ফোল্ডারে তুলে সেখানে `unzip -o math-class-upgrade-changes.zip` চালাও। এতে database, `.env` বা `hybrid-question-maker/` বদলায় না।
3. `pip install --user -r requirements.txt` (virtualenv থাকলে `--user` ছাড়া)।
4. নিচের মতো `.env` ভরো, তারপর Web ট্যাবে **Reload** চাপো।

নতুন table `push_outbox` (migration 024) চালুর সময় নিজে থেকে তৈরি হয়; তার আগে database-এর backup-ও নেয়। `BACKEND_AUTO_MIGRATE=0` থাকলে একবার 1 করে reload দাও। migration ব্যর্থ হলে error log দেখো; পুরনো ডেটা বদলায় না।

`static/icons/icon-192.png` আর `icon-512.png` সার্ভারে আছে কিনা দেখো। তোমার ZIP-এ এই ফোল্ডার ছিল না।

## ২. VAPID key (একবারই)
আগে থেকে key থাকলে **সেটাই রাখো**, বদলালে সবাইকে আবার notification চালু করতে হবে। না থাকলে নিজের কম্পিউটারে বা Bash console-এ:

```
python -c "
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import serialization as s
import base64
b=lambda d: base64.urlsafe_b64encode(d).rstrip(b'=').decode()
k=ec.generate_private_key(ec.SECP256R1())
print('VAPID_PUBLIC_KEY='+b(k.public_key().public_bytes(s.Encoding.X962,s.PublicFormat.UncompressedPoint)))
print('VAPID_PRIVATE_KEY='+b(k.private_numbers().private_value.to_bytes(32,'big')))
"
```
দুটো লাইন `.env`-এ বসাও, সাথে `VAPID_CLAIMS_EMAIL=তোমার@email`। Private key কাউকে দেবে না।

## ৩. `.env` সেটিং
প্রজেক্টের মূল ফোল্ডারের `.env`-এ (Render হলে Environment ট্যাবে)। সব না লিখলে default চলবে। ভুল মান দিলে log-এ warning আসে আর default ব্যবহার হয়।

| নাম | Default | কাজ |
|---|---|---|
| PUSH_ENABLED | true | false = ফোন push বন্ধ, বাকি সব চলবে |
| VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY | খালি | না থাকলে শুধু push বন্ধ |
| VAPID_CLAIMS_EMAIL | EMAIL_ADDRESS | push service-এর যোগাযোগ email |
| CHAT_PUSH_TTL_SECONDS | 259200 | chat push কতক্ষণ অপেক্ষা করবে |
| ANNOUNCEMENT_PUSH_TTL_SECONDS | 259200 | ঘোষণার push (chat থেকে আলাদা) |
| PUSH_DEFAULT_TTL_SECONDS | 259200 | note, test, doubt |
| PUSH_RETRY_ENABLED | true | ব্যর্থ হলে আবার চেষ্টা |
| PUSH_RETRY_MAX_ATTEMPTS | 8 | মোট চেষ্টা |
| PUSH_RETRY_BASE_DELAY_SECONDS | 60 | প্রথম বিরতি, প্রতিবার দ্বিগুণ |
| PUSH_RETRY_MAX_DELAY_SECONDS | 3600 | সর্বোচ্চ বিরতি (server Retry-After বেশি চাইলে সেটা) |
| PUSH_RETRY_BATCH_SIZE | 50 | একবারে কত job |
| PUSH_RETRY_POLL_INTERVAL_SECONDS | 30 | কত পরপর queue দেখবে |
| PUSH_SEND_TIMEOUT_SECONDS | 10 | একটা পাঠানোর সর্বোচ্চ সময় |
| PUSH_INLINE_BUDGET_SECONDS | 20 | এক request-এর পর মোট সময় |
| PUSH_JOB_RETENTION_SECONDS | 604800 | শেষ হওয়া job রাখার সময় |
| PUSH_WORKER_MODE | inline | inline বা external |
| CHAT_PUSH_SUPPRESS_WHEN_CHAT_ACTIVE | true | প্রাপক chat খুলে থাকলে push নয় |
| CHAT_PUSH_INCLUDE_MESSAGE_PREVIEW | false | lock screen-এ message-এর লেখা |
| PUSH_NOTIFICATION_ICON | /static/icons/icon-192.png | `/static/` দিয়ে শুরু হতে হবে |
| ANNOUNCEMENT_DUPLICATE_WINDOW_SECONDS | 60 | দুবার submit আটকায়, 0 = বন্ধ |

## ৪. TTL আর retry এক জিনিস নয়
- **TTL:** push service (Google/Mozilla/Apple) বন্ধ ফোনের জন্য কতক্ষণ push ধরে রাখতে পারে।
- **Retry:** আমাদের server push service-কে দিতে না পারলে কখন আবার চেষ্টা করবে।

Push service গ্রহণ করলে আমরা আর পাঠাই না। ফোনে পৌঁছানোর **কোনো নিশ্চয়তা নেই**: browser, ফোনের battery setting আর subscription-এর ওপর নির্ভর করে। TTL পার হলেও message আর ঘোষণা website-এ থাকে।

## ৫. Worker
- **inline (default):** কোনো আলাদা কাজ লাগে না। request-এর উত্তর পাঠানোর পর push যায়, আর পরের visit-গুলোতে retry হয়। কেউ site-এ না এলে বা host ঘুমালে job database-এ অপেক্ষা করে।
- **সময়মতো retry চাইলে:** plan-এ Scheduled/Always-on task থাকলে `python /home/USERNAME/PROJECT/scripts/push_worker.py --once` (scheduled) অথবা `--once` ছাড়া (always-on)।
- **Render:** আলাদা worker service SQLite disk ভাগ করতে পারে না, তাই inline রাখো। Free disk স্থায়ী নয়, restart-এ database হারাতে পারে।
- **PythonAnywhere free:** বাইরের কিছু push host আটকানো থাকতে পারে। error log-এ `push:` খোঁজো।

## ৬. টেস্ট করা
1. ছাত্র হিসেবে login → bell → **Enable Notifications** → Allow।
2. অন্য ছাত্র দিয়ে message পাঠাও (প্রাপকের chat বন্ধ রেখে)।
3. Teacher থেকে ঘোষণা দাও।
4. ফোন offline করে পাঠাও, পরে online করো।
5. Queue দেখতে: `sqlite3 database.db "select id,kind,status,attempts,last_error from push_outbox order by id desc limit 10"`

iPhone/iPad-এ iOS 16.4+ আর site-টা "Add to Home Screen" করতে হয়। কিছু in-app browser-এ push চলে না। Permission "Blocked" থাকলে browser setting থেকে খুলতে হবে।

## ৭. অন্যান্য পরিবর্তন
- **Username:** Register form-এ ঐচ্ছিক ঘর। ছোট হাতে সেভ হয়; খালি থাকলে আগের মতো নিজে তৈরি হয়। পুরনো username বদলায় না।
- **AI-র নাম:** AI আসল নামের বদলে placeholder পায়; উত্তরে server হুবহু সেভ করা নাম বসায়। পুরনো chat-এ আগে অনুবাদ হওয়া নাম বদলায় না। ৩ অক্ষরের কম নাম আগের লেখার ভেতরে mask হয় না।
- **Permanent delete মুছে ফেলে:** account, পরীক্ষা, ফল, উত্তর, attendance, login history, AI chat, doubt, তার chat conversation (**অন্যজনের message সহ**), notification, push subscription/job, তার পাঠানো ছবি/ফাইল ও profile ছবি।
- **থেকে যায়:** `audit_log`, `impersonation_log`, `activity_log` (পুরনো লাইনে নাম থাকতে পারে), contact request, আগে থেকে থাকা backup, আর মুছে যাওয়া conversation-এ **অন্যজনের পাঠানো ছবি/ফাইল** (Cloudinary/disk-এ)।

# Google Meet Live Classes: Setup ও Deployment

## ১. কী তৈরি হয়েছে
- Teacher একবার Google account connect করেন। এরপর প্রতিটা class-এর জন্য server নিজেই `spaces.create` দিয়ে Meet বানায়।
- Teacher: `/teacher/live-classes` (create, edit, reschedule, cancel, end, copy link, open Meet, Meet status)।
- Student: `/live-classes` এবং dashboard-এর card। Meet link student-এর page-এ লেখা থাকে না; Join চাপলে server class ও সময় যাচাই করে redirect করে।
- সব সময় IST (Asia/Kolkata)।

## ২. Google Cloud Console
1. https://console.cloud.google.com → উপরে project selector → **New Project**।
2. **APIs & Services → Library** → `Google Meet REST API` → **Enable**।
3. **Google Auth Platform** (আগের নাম OAuth consent screen): App name, support email দাও। Audience = **External**।
4. **Data Access → Add or remove scopes**: `openid`, `.../auth/userinfo.email`, `https://www.googleapis.com/auth/meetings.space.created`।
5. **Audience → Publish app** (status = **In production**)।
   - `Testing` অবস্থায় রাখলে refresh token **৭ দিনে** শেষ হয়ে যায়, প্রতি সপ্তাহে আবার connect করতে হবে।
   - Verification না করলে connect করার সময় "Google hasn't verified this app" দেখাবে। নিজের app হলে **Advanced → Go to ... (unsafe)** দিয়ে এগোনো যায়। Unverified app-এর ১০০ user-এর সীমা আছে; এখানে শুধু teacher connect করেন।
6. **Clients → Create client → Web application**।
   - Authorized redirect URI: `https://YOURNAME.pythonanywhere.com/teacher/google/callback`
   - Local test-এর জন্য চাইলে: `http://localhost:5000/teacher/google/callback`
7. **Client ID** ও **Client Secret** কপি করো।

## ৩. `.env`
```
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
GOOGLE_REDIRECT_URI=https://YOURNAME.pythonanywhere.com/teacher/google/callback
GOOGLE_OAUTH_SCOPES=
GOOGLE_TOKEN_ENCRYPTION_KEY=...
LIVE_CLASS_TEACHER_NAME=Arnab Sir
```
Encryption key একবার বানাও:
```
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```
Key বদলালে বা হারালে Google আবার connect করতে হবে।

## ৪. PythonAnywhere deployment
1. **Backup**: `database.db`, `.env`, `uploads/` আলাদা জায়গায় কপি করো।
2. নতুন code upload করো। নিজের `database.db`, `.env`, `.secret_key`, `uploads/` মুছবে না (ZIP-এ এগুলো নেই)।
3. Bash console: `pip install --user -r requirements.txt` (virtualenv থাকলে `--user` ছাড়া)।
4. `.env`-এ উপরের value বসাও।
5. **Web → Reload**। Migration `026_live_classes` নিজে চলে, আগে `backups/`-এ database backup নেয়। যাচাই: `python -m backend.db.migrations status`
6. Free account হলে outbound access পরীক্ষা করো:
```
curl -sI https://oauth2.googleapis.com/token | head -1
curl -sI https://meet.googleapis.com/v2/spaces | head -1
```
যেকোনো HTTP status (404/405/401-ও) মানে পৌঁছাচ্ছে। `ProxyError` বা `403 Forbidden` from proxy এলে domain-টা allowlist-এ নেই।
7. Teacher login → **Live Classes → Connect Google account** → Meet permission-এ tick দাও।

**Rollback:** আগের code ফিরিয়ে Reload করলেই হয়; নতুন দুটো table থাকলেও পুরোনো code-এর ক্ষতি নেই।

## ৫. প্রথমবার আসল Meet দিয়ে যাচাই (অবশ্যই করো)
1. ২-৩ মিনিট পরের একটা test class বানাও।
2. Teacher account-এ **Open Meet**।
3. অন্য phone-এ student login → **Join** → "Ask to join" আসে কি না দেখো → admit করো।
4. Google account ছাড়া/অন্য account-এ কী হয় সেটাও দেখো।
5. **End class now** → সবাই call থেকে বেরিয়ে যায় কি না দেখো।

## ৬. সীমাবদ্ধতা (সৎভাবে)
- **৬০ মিনিট পরে auto-termination আমাদের site করে না।** Class status `Completed` হয় (কেউ live class page খুললে database-এ লেখা হয়), Join বন্ধ হয়; কিন্তু চলমান Meet call বন্ধ করতে **End class now / End Meet call** চাপতে হবে (`spaces.endActiveConference`)। Free account-এ Google নিজেই ৩+ জনের call ৬০ মিনিটে শেষ করে, ১০০ জন পর্যন্ত। তাই Duration ৬০-এর বেশি দিলেও call লম্বা হয় না।
- **Meet space delete করার API নেই।** Cancel করলে: database-এ Cancelled, চলমান call থাকলে end, access type `RESTRICTED`। পুরোনো link তবু অস্তিত্বে থাকে।
- **Link share আটকানো যায় না।** Student একবার Join করলে link জানতে পারে। আসল সুরক্ষা হলো Meet-এর "Ask to join": অচেনা নাম admit করবে না। `GOOGLE_MEET_ACCESS_TYPE=OPEN` ব্যবহার কোরো না।
- Personal (free) account-এ `TRUSTED` হলে invite না থাকা student-দের সাধারণত admit করতে হবে। ১০০ জনের class-এ এটা হাতে করতে হয় ("Admit all" সাবধানে)।
- Google-এর create call-এ idempotency key নেই। Google meeting বানালো কিন্তু উত্তর হারিয়ে গেল (timeout), এমন হলে retry-তে একটা অব্যবহৃত খালি Meet থেকে যেতে পারে। Database-এ duplicate class হয় না।
- Batch ব্যবস্থা project-এ নেই, তাই **Class** দিয়ে access ঠিক হয়। Subject/Chapter হাতে লেখা।
- নতুন class-এর জন্য push notification পাঠানো হয় না।

## ৭. সমস্যা হলে
| দেখছ | করণীয় |
|---|---|
| `redirect_uri_mismatch` | Console ও `.env`-এর URI অক্ষরে অক্ষরে এক করো |
| "connected again" | Reconnect; app `In production` আছে কি না দেখো |
| "Google refused the request" | Meet REST API Enable ও Meet permission tick দেখো |
| Create-এ HTTP 400/403 চলতে থাকে | `GOOGLE_OAUTH_SCOPES`-এ `https://www.googleapis.com/auth/meetings.space.settings` যোগ করে (openid, email, space.created সহ) reconnect করো |

## ৮. Test mode (শুধু নিজের computer)
`FLASK_DEBUG=1`, `FORCE_HTTPS=0`, `GOOGLE_MEET_MOCK=1`। সব page-এ **TEST MODE** লেখা থাকে, আসল Meet তৈরি হয় না। PythonAnywhere-এ এটা কাজ করে না।

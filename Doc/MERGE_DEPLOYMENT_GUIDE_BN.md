# ডিপ্লয় গাইড ও checklist

## ১. PythonAnywhere (Unpredictable Class)
- [ ] SQLite DB ও `uploads/` ব্যাকআপ নিন।
- [ ] কোড আপলোড, `pip install -r requirements.txt`, পুরনো `.env` রাখুন।
- [ ] `MATHCLASS_LEGACY_NAIVE_TZ=UTC` যোগ করুন (পুরনো সময় ঠিক দেখানোর জন্য)।
- [ ] Reload; migration 020–024 নিজে চলবে।
- [ ] প্রথমে `CHAT_STATUS_ENABLED=0` রেখে chat পরীক্ষা করুন।

Engine চালুর সময় আবশ্যিক: `CHAT_STATUS_ENABLED=1`, `CHAT_STATUS_API_URL=https://<name>.vercel.app`, `CHAT_STATUS_JWT_SECRET` (32+ অক্ষর)।
ঐচ্ছিক: `CHAT_STATUS_ISSUER`, `CHAT_STATUS_AUDIENCE`, `CHAT_STATUS_TOKEN_TTL_SECONDS`, `CHAT_STATUS_HEARTBEAT_SECONDS`, `CHAT_STATUS_ONLINE_WINDOW_SECONDS`, `CHAT_STATUS_RECEIPT_POLL_SECONDS`।
Push: `CHAT_PUSH_SENDER=python` রাখুন; বিদ্যমান VAPID key বদলাবেন না। Queue চালাতে scheduled task: `python scripts/push_worker.py --once`।

## ২. Vercel (Chat Status Engine)
- [ ] Root Directory: `chat-status-engine`
- [ ] আবশ্যিক: `CHAT_STATUS_ENABLED`, `CHAT_STATUS_RECEIPTS_ENABLED`, `CHAT_STATUS_MONGODB_URI`, `CHAT_STATUS_DATABASE_NAME` (HQM-এর থেকে আলাদা), `CHAT_STATUS_JWT_SECRET` (Unpredictable Class-এর সমান), `CHAT_STATUS_ISSUER`, `CHAT_STATUS_AUDIENCE`, `CHAT_STATUS_CORS_ORIGINS` (হুবহু Unpredictable Class origin)।
- [ ] `CHAT_NOTIFICATION_ENABLED` ও `CHAT_NOTIFICATION_RETRY_ENABLED` বন্ধ রাখুন।
- [ ] Presence, rate limit, worker secret, `CHAT_VAPID_*`: `chat-status-engine/.env.example` ও `DEPLOYMENT_GUIDE_BN.md` দেখুন।

## ৩. Render (HQM)
- [ ] বিদ্যমান dashboard value (Gemini key, Mongo URI, DB name, SSO secret) অপরিবর্তিত রাখুন।
- [ ] OpenAI/Groq ঐচ্ছিক।
- [ ] `render.yaml` হলো Phase 2.1-এর সংস্করণ।

## ৪. যাচাই
- [ ] দুটি student দিয়ে sent → delivered → লাল seen, online/offline, last seen।
- [ ] Engine বন্ধ করে দেখুন সাধারণ chat চলে কিনা।
- [ ] Teacher থেকে HQM launch ও import।
- [ ] সব পাতায় IST।

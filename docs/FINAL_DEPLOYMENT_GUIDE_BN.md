# ডিপ্লয়মেন্ট গাইড

## ১. গোপন কী বানান
`python3 -c "import secrets; print(secrets.token_hex(32))"`
এই একই মান দুই জায়গায় দেবেন: Render এবং PythonAnywhere-এর `CAMERA_HMAC_SECRET`।

## ২. Render
1. পুরো প্রোজেক্ট আপনার বর্তমান GitHub repository-তে push করুন (আলাদা repo লাগবে না)।
2. New > Web Service > সেই repo।
3. Runtime: **Docker**
4. **Root Directory:** `one way calling/calling-server`
5. Dockerfile Path: `./Dockerfile`
6. **Build Command:** নেই (Dockerfile-ই build করে)
7. **Start Command:** নেই (Dockerfile-এর ENTRYPOINT চালায়: `/usr/local/bin/goppo-calling`)
8. Health Check Path: `/health`
9. Environment:
   - `CAMERA_HMAC_SECRET` = ধাপ ১-এর মান
   - `ALLOWED_ORIGINS` = `https://আপনার-নাম.pythonanywhere.com` (শেষে কোনো path নয়)
   - TURN: `TURN_URLS` ও `TURN_SHARED_SECRET` (অথবা `TURN_STATIC_USERNAME`/`TURN_STATIC_PASSWORD`)। TURN ছাড়া মোবাইল ডেটায় সংযোগ না-ও হতে পারে।
   - ঐচ্ছিক: `ADMIN_PASSWORD` (নতুন, শক্ত password)

**জরুরি:** Render-এর কোনো variable-এর মান `#` দিয়ে শুরু হলে মুছে দিন। আগের example ফাইল থেকে মন্তব্যসহ copy করে থাকলে সেটি আসল secret নয়; নতুন মান দিন।

## ৩. PythonAnywhere
1. আগে `database.db` ও `.env` backup নিন।
2. নতুন কোড আপলোড করুন, কিন্তু আপনার লাইভ `database.db`, `.env`, `uploads/` রেখে দিন।
3. পুরনো `camera-engine/` ফোল্ডার থাকলে মুছে দিন।
4. `.env`-এ:
   ```
   CAMERA_ENGINE_URL=https://আপনার-সার্ভিস.onrender.com
   CAMERA_HMAC_SECRET=<ধাপ-১-এর-মান>
   ```
5. Web tab > **Reload**।

## ৪. পরে Render URL বদলানো
শুধু `.env`-এর `CAMERA_ENGINE_URL` বদলে **Reload** দিন। কোনো source code বদলাতে হবে না। `https://`, `wss://` বা শুধু host নাম, তিনটিই চলে। নতুন service-এও একই `CAMERA_HMAC_SECRET` ও `ALLOWED_ORIGINS` থাকতে হবে।

## ৫. পরীক্ষা
1. `https://আপনার-সার্ভিস.onrender.com/ready` খুলে `"ready": true` দেখুন।
2. Teacher > Camera access থেকে A → B অনুমতি দিন।
3. দুটি আসল ফোনে (একটি Wi-Fi, একটি মোবাইল ডেটা) Allow, Deny, Stop, Revoke পরীক্ষা করুন।

## ৬. Rollback
`CAMERA_ENGINE_URL` ফাঁকা করে Reload দিলে ফিচার বন্ধ হয়ে যায়।

দ্রষ্টব্য: Render free instance ঘুমিয়ে পড়ে, তাই প্রথম সংযোগে দেরি হতে পারে। শেয়ার করার সময় B-র chat page খোলা থাকতে হবে।

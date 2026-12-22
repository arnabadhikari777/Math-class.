# Chat Phase 2: Delivered status, Media, Clear Chat ও Teacher Recovery

## ১. কী কী যোগ হলো
- **Delivered:** ফোনে notification দেখানো হলে service worker `/api/chat/push-ack`-এ signed token পাঠায়। Chat page খোলা থাকা লাগে না। App খোলা থাকা অবস্থায় message পৌঁছালে আগের মতোই Delivered হয়। Seen কখনো পেছনে যায় না।
- **Media:** Camera, Photo or video, Document মেনু; video preview ও chat-এর ভেতরে play; upload progress ও retry।
- **⋮ মেনু → Clear Chat**, IndexedDB cache, Teacher Dashboard → **Chat Recovery**।

## ২. Environment variables (PythonAnywhere-এর `.env`; সবগুলো optional)
| Variable | Default | কাজ |
|---|---|---|
| `CHAT_MAX_IMAGE_SIZE_MB` | 10 (1-25) | একটি ছবির সর্বোচ্চ সাইজ। Cloudinary free plan-এ সীমা 10 MB |
| `CHAT_MAX_VIDEO_SIZE_MB` | 50 (1-95) | একটি ভিডিওর সর্বোচ্চ সাইজ |
| `CHAT_CLEAR_RETENTION_DAYS` | 30 (1-365) | দুজন Clear করার পর কত দিন Restore করা যাবে। শুধু নতুন deletion-এ প্রযোজ্য |
| `CHAT_BACKUP_DIR` | project-এর পাশে `mathclass_chat_backups` | Backup folder |

Document-এর সীমা আগের মতোই 10 MB।

## ৩. Database migration `025_chat_clear_recovery`
শুধু তিনটি নতুন table; পুরোনো কোনো table বা row বদলায় না। App reload হলে নিজে চলে (চলার আগে database backup নেয়)।
- `chat_clears`: প্রতি ব্যবহারকারীর "এই message id পর্যন্ত Clear" watermark
- `chat_deletion_batches`: এক একটি deletion lifecycle (pending / restored / purging)
- `chat_deletion_items`: কোন lifecycle-এ কোন message

## ৪. Clear, Backup, Recovery কীভাবে কাজ করে
1. A Clear করলে শুধু A-র watermark বসে। Database থেকে কিছু মোছে না।
2. যে message-গুলো **দুজনই** Clear করেছে, সেগুলো নিয়ে একটি batch হয় এবং timer শুরু হয়। পরের নতুন message পুরোনো timer-এ পড়ে না। তাই একই দুজনের chat list-এ একাধিকবার আসতে পারে।
3. Batch-এর backup: `manifest.json` (conversation, user, message id, message, edit, hidden row) + attachment ফাইল, সঙ্গে SHA-256 checksum।
4. Restore করার আগে checksum যাচাই হয়। Backup নষ্ট বা অসম্পূর্ণ হলে Restore হয় না। Original ID, সময় ও reply সম্পর্ক অক্ষত থাকে। দুবার চাপলেও duplicate হয় না।
5. সময় শেষ হলে message row, ফাইল, Cloudinary ছবি, backup ও record মোছে। **যাচাই করা backup ছাড়া কিছু মোছে না।**

**Worker:** আলাদা cron বাধ্যতামূলক নয়। Site-এ request এলে ঘণ্টায় সর্বোচ্চ একবার, এবং Chat Recovery page খুললে চলে। কেউ site না খুললে মোছা পরে হবে। চাইলে PythonAnywhere Scheduled Task: `python scripts/chat_retention_worker.py` (project folder থেকে)।

## ৫. PythonAnywhere deployment
1. `database.db`, `uploads/`, `.env` আলাদা জায়গায় copy করে রাখো। পুরোনো project folder-এরও একটা ZIP রাখো।
2. নতুন ZIP-এর ফাইল project folder-এ বসাও। `database.db`, `uploads/`, `.env` মুছবে না।
3. দরকার হলে উপরের variable `.env`-এ যোগ করো। নতুন কোনো Python package লাগে না।
4. Web tab → **Reload**।
5. Error log দেখো, তারপর দুটি test account দিয়ে পরীক্ষা করো।

**Disk সতর্কতা:** ভিডিও এই server-এর disk-এ থাকে, আর pending chat-এর backup আরেকটা copy বানায়। Free account-এর জায়গা কম, তাই `CHAT_MAX_VIDEO_SIZE_MB` কমিয়ে 15-20 রাখা ভালো। Backup একই disk-এ থাকে এবং encrypted নয়; তাই এটা disk নষ্ট হওয়ার বিরুদ্ধে সুরক্ষা নয়।

## ৬. Vercel ও GitHub Actions
কোনো পরিবর্তন নেই, redeploy লাগবে না। `CHAT_PUSH_SENDER=python` (default) রাখতে হবে। `rust` দিলে push payload-এ acknowledgement token থাকে না, তাই notification থেকে Delivered হবে না।

## ৭. Rollback
পুরোনো project ফাইল ফিরিয়ে Reload করো। নতুন table থেকে গেলে ক্ষতি নেই। তবে মনে রাখো:
- পুরোনো code Clear চেনে না, তাই **Clear করা (এখনো purge না হওয়া) message আবার দেখা যাবে**।
- নতুন ভিডিও message-এ ভিডিও দেখা যাবে না।
- Purge হয়ে যাওয়া data ফেরে না। Deploy-এর আগের `database.db` ফিরিয়ে দিলে deploy-এর পরের সব data হারাবে।

## ৮. সীমাবদ্ধতা
- ফোনের battery saver, বন্ধ notification permission বা offline অবস্থায় acknowledgement দেরিতে আসে বা আসে না। তখন Sent-ই থাকে (app খুললে Delivered)। iPhone-এ Web Push-এর জন্য PWA install করতে হয়।
- সেভ করা copy দেখায় যখন chat page খোলা গেছে কিন্তু message আনা যাচ্ছে না। পুরো offline-এ page নিজে খোলে না।
- Cache logout-এর পরেও ওই ডিভাইসে থাকে (প্রতি student-এর আলাদা)। Shared ডিভাইসে এটা মাথায় রাখো।
- 15 MB-এর বড় পাওয়া ভিডিও/ফাইল নিজে থেকে cache হয় না।
- অন্য ডিভাইসে Clear করলে, এই ডিভাইস ওই chat আবার server-এর সাথে sync না করা পর্যন্ত পুরোনো cache থাকে।

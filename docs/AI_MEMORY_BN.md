# Student AI Memory + Auto Reply

## কীভাবে কাজ করে
- আসল data SQLite-এই থাকে। Qdrant-এ যায় শুধু vector আর id (message-এর লেখা যায় না)।
- একটি shared collection; প্রতিটা search/delete-এ `owner_id` filter বাধ্যতামূলক। Result আবার SQLite থেকে যাচাই হয়, তাই delete/hide/clear/edit হওয়া message পুরনো vector থেকে ফিরে আসতে পারে না।
- Message/clear/hide/settings বদলালে DB trigger ওই student-কে "stale" চিহ্নিত করে; worker SQLite আর Qdrant মিলিয়ে নেয় (retry + backoff সহ)।
- দুটো switch (Settings > AI memory & Auto Reply), দুটোই default OFF।

## কোন chat সেভ হয়
- `AI_MEMORY_INDEX_ALL=1` (default): সব ছাত্রের student-to-student chat, পুরনোগুলোসহ, vector database-এ যায়। Switch চালু না করলে AI সেগুলো **ব্যবহার করে না**।
- বাদ থাকে: teacher chat, স্বয়ংক্রিয় AI reply, delete/clear করা message।
- লেখা embedding তৈরির জন্য AI provider-এ (Gemini/OpenAI) পাঠানো হয়। ছাত্র ও অভিভাবকদের এটা জানাও।
- পুরনো history একবারে তুলতে: `python scripts/ai_memory_worker.py --reconcile`, তারপর worker চালু রাখো।

## একটি ইচ্ছাকৃত সীমা
Auto Reply অন্য ছাত্র পড়ে। তাই তার context-এ থাকে **শুধু ওই দুজনের chat**। Marks, test-এর উত্তর, doubts, অন্য কারও সাথের chat ব্যবহার হয় না (privacy ও exam integrity)। এগুলো শুধু ছাত্রের নিজের AI Assistant ব্যবহার করে।

## Qdrant Cloud সেটআপ
1. https://cloud.qdrant.io এ account খুলে একটি Free cluster বানাও।
2. Cluster URL (`:6333` সহ) আর একটি Database API key নাও।
3. `.env`:
```
QDRANT_ENABLED=1
QDRANT_URL=https://xxxx.cloud.qdrant.io:6333
QDRANT_API_KEY=...
```
Collection ও index নিজে থেকেই তৈরি হয়। Embedding-এর জন্য আগের `GEMINI_API_KEY`-ই লাগে।
Free cluster এক সপ্তাহ ব্যবহার না হলে suspend, চার সপ্তাহ হলে delete হতে পারে। নতুন cluster বানালে `python scripts/ai_memory_worker.py --rebuild`।

## PythonAnywhere ডিপ্লয়
1. আগে backup: `python -m backend.db.migrations backup`
2. নতুন code upload করো (`.env` আর `database.db` রেখে দাও)।
3. `pip install -r requirements.txt` (তোমার virtualenv-এ)। qdrant-client-এর সাথে numpy, grpcio ইত্যাদি আসে, তাই disk quota দেখে নাও।
4. `.env`-এ উপরের variable বসাও।
5. `python -m backend.db.migrations migrate`
6. `python scripts/ai_memory_worker.py --health`
7. Web tab থেকে Reload।

**Free account:** শুধু allowlist-এর site-এ যাওয়া যায়। তোমার cluster-এর host allowlist-এ আছে কিনা আমি যাচাই করতে পারিনি। `--health`-এ `403 Forbidden` / ProxyError এলে PythonAnywhere-কে allowlist করার অনুরোধ করো, অথবা paid account নাও। ততক্ষণ chat স্বাভাবিক চলবে; Auto Reply শুধু সাম্প্রতিক chat দেখে উত্তর দেবে।

## Worker
- Default `AI_MEMORY_WORKER_MODE=inline`: কোনো request-এর পরে অল্প অল্প কাজ হয়। আলাদা service লাগে না। কিন্তু site-এ কোনো traffic না থাকলে কিছু চলে না, আর AI call চলার সময় একটি web worker ব্যস্ত থাকে।
- বেশি ছাত্র হলে: `.env`-এ `external`, আর always-on task: `python scripts/ai_memory_worker.py`।
- Scheduled task (`--once`) দিলে reply অনেক দেরিতে যেতে পারে, আর 900 সেকেন্ডের পুরনো message-এর উত্তর দেওয়া হয় না।

## Rollback
- দ্রুত বন্ধ: `AI_AUTO_REPLY_ENABLED=0`, `AI_MEMORY_ENABLED=0`, তারপর Reload।
- পুরো rollback: আগের code ফেরত দাও, তারপর (নতুন code-এর কপি থেকে) `python -m backend.db.migrations rollback 031_ai_memory`। Chat/result data অক্ষত থাকে; guardian consent আর auto-reply-র record মুছে যায়। Qdrant collection console থেকে delete করো।

## Security ও পরিচিত সীমাবদ্ধতা
- **অভিভাবকের সম্মতি:** ছাত্ররা নাবালক হলে আইন অনুযায়ী লাগতে পারে। `AI_REQUIRE_GUARDIAN_CONSENT=1` করে `--guardian <id> yes` দিয়ে record করো। এটা verifiable parental consent system নয়।
- যে classmate message লিখেছে তার আলাদা সম্মতি নেওয়া হয় না। তার লেখা AI provider-এ যেতে পারে। এটা school-এর privacy notice-এ জানানো উচিত।
- Reply যাচাই (rule + দ্বিতীয় AI call) ভুল কমায়, পুরোপুরি বন্ধ করে না। Prompt injection-এর ক্ষেত্রেও একই কথা।
- `AI_MEMORY_MIN_SCORE=0.62` আসল data-য় যাচাই করা হয়নি। অপ্রাসঙ্গিক জিনিস এলে বাড়াও।
- Teacher chat memory বা Auto Reply-তে নেই। Attachment-এর মধ্যে শুধু `.txt` পড়া হয়; বাকিগুলোর caption ও নাম।
- প্রতি ছাত্রের 100000 message, 500 answer, 200 doubt পর্যন্ত। History খুব বড় হলে sync ধীর হবে, Qdrant free cluster আর embedding quota-ও ভরতে পারে।
- দুজনেই memory চালু রাখলে একই message দুবার embed হয়।
- `QDRANT_ENABLED` বা `QDRANT_SYNC_ENABLED` বন্ধ থাকলে consent তুলে নেওয়া vector মোছা হয় না যতক্ষণ আবার চালু না করো (তবে ব্যবহারও হয় না)।
- Offline মানে গত 45 সেকেন্ডে site-এ কোনো activity নেই।
- একজন ছাত্রের নিজের `ai_remember_chats` switch আগের AI Assistant history-র জন্যই; এটা আলাদা।

## টেস্ট
`python -m pytest -q --ignore=tests/browser`
Qdrant-এর আসল client in-memory mode-এ চলে; embedding ও AI উত্তর নকল। আসল Qdrant Cloud, আসল AI, আর PythonAnywhere-এ টেস্ট করা হয়নি।

## বাস্তবায়ন রিপোর্ট
**নতুন file**
- `backend/db/m031_ai_memory.py` - নতুন table ও trigger (additive)
- `backend/services/ai_memory.py` - memory, sync, retrieval, consent
- `backend/services/auto_reply.py` - Auto Reply ও inline worker
- `backend/services/qdrant_store.py` - Qdrant client
- `scripts/ai_memory_worker.py`, `tests/test_ai_memory.py`, `docs/AI_MEMORY_BN.md`

**বদলানো file**
- `backend/ai/provider.py` - `embed()` (আগের key rotation ব্যবহার করে)
- `backend/ai/context.py`, `backend/routes/api/ai_api.py` - AI Assistant-এ memory; teacher "view as" হলে বন্ধ
- `backend/services/chat_service.py` - automatic reply পাঠানো (online দেখায় না, edit করা যায় না)
- `backend/services/settings_service.py`, `backend/routes/web/settings.py`, `templates/student/settings.html`
- `backend/db/migrations.py`, `backend/bootstrap.py`, `requirements.txt`, `.env.example`
- `tests/test_backend.py`, `tests/test_migrations_upgrade.py`, `tests/security_sql_review.json` - নতুন migration ও পর্যালোচিত SQL যোগ

**টেস্টের ফল (2026-12-29)**
- আগে: 829 passed, 10 skipped
- পরে: 854 passed, 10 skipped, 0 failed (`tests/browser` চালানো হয়নি)
- `scripts/scan_secrets.py`-এর `docs/FINAL_DEPLOYMENT_GUIDE_BN.md:31` সতর্কতাটি আগে থেকেই ছিল।

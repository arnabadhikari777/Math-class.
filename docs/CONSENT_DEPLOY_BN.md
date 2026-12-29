# Consent ও AI Memory: deploy, test, rollback

## কী করে, কোন ফাইলে
Terms, AI Data Processing ও Auto Reply-এর আলাদা সম্মতি। দুই পক্ষের সম্মতি ছাড়া chat AI-তে যায় না।
ফাইল: `backend/services/consent.py`, `backend/routes/web/consent_pages.py`, `backend/db/m032_consent.py`, `scripts/ai_memory_worker.py`।
Table: `consent_events` (ইতিহাস), `ai_guardian_consent`, `ai_memory_index`, `ai_memory_dirty`।

## Environment
`OPENAI_API_KEY`, `GROQ_API_KEY`, `QDRANT_ENABLED=1`, `QDRANT_URL`, `QDRANT_API_KEY`,
`AI_EMBEDDING_PROVIDER=openai`, `AI_EMBEDDING_MODEL=text-embedding-3-small`, `AI_REQUIRE_GUARDIAN_CONSENT=1`।
পুরনো `.env` overwrite করবেন না, শুধু লাইনগুলো যোগ বা বদল করুন।

## PythonAnywhere-এ deploy
1. SQLite database, `.env` ও পুরনো কোডের backup নিন।
2. নতুন কোড upload করুন (`.env` ও database বাদে), তারপর `pip install -r requirements.txt`।
3. Web tab থেকে Reload করুন। Migration `032_consent` নিজে চলে।
4. `python scripts/ai_memory_worker.py --health`
5. PythonAnywhere থেকে OpenAI ও Qdrant Cloud-এ outbound access আছে কি না যাচাই করুন।

## Guardian ও পুরনো chat
- Guardian-এর লিখিত সম্মতি হাতে নিয়ে teacher চালাবেন: `python scripts/ai_memory_worker.py --guardian ID yes` (তুলতে `no`)।
- আগে report দেখুন: `python scripts/ai_memory_worker.py --backfill`
- তারপর import: `python scripts/ai_memory_worker.py --backfill --apply`

## Test
`PYTHONPATH=.:tests python -m unittest discover -s tests -t .`

## Troubleshoot
AI Memory চালু না হলে দেখুন: account verified কি না, Terms ও AI সম্মতি, AI chat memory switch, guardian রেকর্ড, API key।

## Rollback
**আগে `.env`-এ `AI_MEMORY_ENABLED=0` ও `QDRANT_ENABLED=0` দিন।** পুরনো কোড consent ছাড়াই chat index করতে পারে।
তারপর পুরনো কোড ফিরিয়ে Reload করুন। নতুন table থাকলে ক্ষতি নেই; database restore করলে পরের data হারাবে।

## বাকি (মালিক ও আইনি সিদ্ধান্ত)
প্রতিষ্ঠানের নাম ও যোগাযোগ, data রাখার মেয়াদ, guardian যাচাই পদ্ধতি আইনত যথেষ্ট কি না,
প্রযোজ্য আইন, বাইরের সেবাগুলোর data নীতি, পূর্ণাঙ্গ Terms ও Privacy লেখা।

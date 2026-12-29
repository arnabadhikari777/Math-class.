# -*- coding: utf-8 -*-
"""AI memory / auto reply worker.

  python scripts/ai_memory_worker.py                 keep running (always-on task; set AI_MEMORY_WORKER_MODE=external)
  python scripts/ai_memory_worker.py --once          one pass (scheduled task)
  python scripts/ai_memory_worker.py --backfill [--apply]   eligibility report / import old chats
  python scripts/ai_memory_worker.py --health        check Qdrant and the embedding key
  python scripts/ai_memory_worker.py --reconcile     re-check every student against SQLite
  python scripts/ai_memory_worker.py --rebuild       same, and re-embed everything (after recreating the cluster)
  python scripts/ai_memory_worker.py --guardian ID yes|no     record / withdraw guardian consent
"""
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app  # noqa: E402,F401  (loads .env, runs pending migrations)
from backend.ai import provider  # noqa: E402
from backend.db.connection import get_db  # noqa: E402
from backend.services import consent, ai_memory, auto_reply, qdrant_store  # noqa: E402

args = sys.argv[1:]
if "--backfill" in args:      # dry run unless --apply; sync_owner re-checks consent for every message
    if "--apply" in args and not qdrant_store.sync_enabled():
        sys.exit("Qdrant sync is off: set QDRANT_ENABLED=1 first.")
    with get_db() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM students")]
        ready = [i for i in ids if ai_memory.has_consent(conn, i)]
        print("students: %d, eligible: %d, excluded: %d" % (len(ids), len(ready), len(ids) - len(ready)))
        print("eligible messages:", sum(len(ai_memory.items(conn, i)) for i in ready))
    if "--apply" in args:
        ok = failed = 0
        for n, i in enumerate(ready, 1):
            try:
                for _ in range(1000):
                    if ai_memory.sync_owner(i):
                        ok += 1
                        break
                else:
                    failed += 1
            except Exception as exc:
                failed += 1
                print("student", i, "failed:", type(exc).__name__)
            print("progress %d/%d" % (n, len(ready)))
        print("done: %d, failed: %d (run again to retry)" % (ok, failed))
elif "--health" in args:
    print("Qdrant:", qdrant_store.health())
    try:
        print("Embedding: ok, dimensions", len(provider.embed(["health check"])[0]), provider.embedding_config())
    except provider.AIError as exc:
        print("Embedding: FAILED", exc.code)
elif "--reconcile" in args or "--rebuild" in args:
    print("students marked:", ai_memory.reconcile(full="--rebuild" in args))
elif "--guardian" in args:
    i = args.index("--guardian")
    sid, answer = int(args[i + 1]), args[i + 2].lower()
    with get_db() as check:
        if not check.execute("SELECT 1 FROM students WHERE id=?", (sid,)).fetchone():
            sys.exit("No student with id %s" % sid)
    with get_db() as conn:
        if answer == "yes":
            conn.execute("INSERT OR REPLACE INTO ai_guardian_consent VALUES (?,?)", (sid, datetime.now().isoformat()))
        else:
            conn.execute("DELETE FROM ai_guardian_consent WHERE student_id=?", (sid,))
        conn.execute("INSERT INTO consent_events (student_id,kind,granted,version,created_at) "   # audit history
                     "VALUES (?, 'guardian', ?, ?, datetime('now'))",
                     (sid, int(conn.execute("SELECT 1 FROM ai_guardian_consent WHERE student_id=?", (sid,)).fetchone() is not None),
                      consent.VERSION))
        conn.commit()
    ai_memory.reconcile()
    print("guardian consent for student %d: %s" % (sid, "yes" if answer == "yes" else "no"))
else:
    while True:
        print(datetime.now().isoformat(timespec="seconds"), auto_reply.run_once(), flush=True)
        if "--once" in args:
            break
        time.sleep(15)

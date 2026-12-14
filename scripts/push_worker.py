# -*- coding: utf-8 -*-
"""Deliver queued Web Push jobs.

  python scripts/push_worker.py --once   one batch (cron / PythonAnywhere scheduled task)
  python scripts/push_worker.py          keep running (always-on task / Render worker sharing the same disk)
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app  # noqa: E402,F401  (loads .env, runs pending migrations)
from backend import config  # noqa: E402
from backend.services import push_service  # noqa: E402

while True:
    print("push jobs handled:", push_service.process_due(budget=280), flush=True)
    if "--once" in sys.argv:
        break
    time.sleep(config.PUSH_RETRY_POLL_INTERVAL_SECONDS)

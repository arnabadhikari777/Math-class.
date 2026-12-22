# -*- coding: utf-8 -*-
"""Optional scheduled run of the chat backup/retention worker:  python scripts/chat_retention_worker.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.bootstrap import app                       # noqa: E402
from backend.services import chat_clear                 # noqa: E402

with app.app_context():
    print(chat_clear.run_due(limit=500))

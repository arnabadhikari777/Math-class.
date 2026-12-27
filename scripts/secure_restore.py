#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Safe restore.   python scripts/secure_restore.py BACKUP_FILE            (only verifies, changes nothing)
                   python scripts/secure_restore.py BACKUP_FILE --apply    (verify, keep a safety copy, then restore)
Stop / reload the web app around a real restore."""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from backend.security import backup  # noqa: E402


def main():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(ROOT, ".env"))
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("backup")
    ap.add_argument("--db", default=os.path.join(ROOT, "database.db"))
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    try:
        print(backup.restore_backup(a.backup, a.db, key=os.environ.get("BACKUP_ENCRYPTION_KEY", ""), apply=a.apply))
        return 0
    except backup.BackupError as exc:
        print("ERROR:", exc); return 1


if __name__ == "__main__":
    sys.exit(main())

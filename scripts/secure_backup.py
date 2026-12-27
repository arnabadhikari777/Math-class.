#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verified database backup.   python scripts/secure_backup.py [--encrypt] [--keep 10] [--out backups/secure]
   python scripts/secure_backup.py --verify backups/secure/database-....db
   python scripts/secure_backup.py --make-key        (prints a new BACKUP_ENCRYPTION_KEY)"""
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
    ap.add_argument("--db", default=os.path.join(ROOT, "database.db"))
    ap.add_argument("--out", default=os.path.join(ROOT, "backups", "secure"))
    ap.add_argument("--keep", type=int, default=10)
    ap.add_argument("--encrypt", action="store_true", help="encrypt with BACKUP_ENCRYPTION_KEY")
    ap.add_argument("--verify", metavar="FILE")
    ap.add_argument("--make-key", action="store_true")
    a = ap.parse_args()
    key = os.environ.get("BACKUP_ENCRYPTION_KEY", "")
    try:
        if a.make_key:
            print(backup.make_key()); return 0
        if a.verify:
            print(backup.verify_backup(a.verify, key)); return 0
        path = backup.create_backup(a.db, a.out, encrypt=a.encrypt, key=key, keep=a.keep)
        print("Backup created and verified:", path)
        print(backup.verify_backup(path, key))
        return 0
    except backup.BackupError as exc:
        print("ERROR:", exc); return 1


if __name__ == "__main__":
    sys.exit(main())

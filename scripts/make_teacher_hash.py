#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Create TEACHER_PASSWORD_HASH for .env (Argon2id). The password is typed hidden and never printed or stored.
   python scripts/make_teacher_hash.py
Then in .env: remove TEACHER_PASSWORD, add the printed TEACHER_PASSWORD_HASH=... line, reload the web app."""
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backend.security.passwords import argon2_available, hash_password  # noqa: E402


def main():
    pw = getpass.getpass("New teacher password: ")
    if len(pw) < 12:
        print("Use at least 12 characters."); return 1
    if getpass.getpass("Repeat: ") != pw:
        print("The two entries differ."); return 1
    if not argon2_available():
        print("(argon2-cffi is not installed - a scrypt hash is used. Run: pip install -r requirements.txt)")
    h = hash_password(pw)
    print("\nTEACHER_PASSWORD_HASH='" + h + "'")
    print("\nKeep the single quotes: a hash contains '$' characters.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

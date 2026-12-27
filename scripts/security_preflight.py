#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pre-deployment security check.   python scripts/security_preflight.py [--audit]
Prints PASS / WARN / FAIL lines and never prints a secret value. Exit code 1 when anything FAILs.
--audit also runs pip-audit (needs: pip install pip-audit) against requirements.txt."""
import os
import stat
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
results = []


def add(level, text):
    results.append((level, text))
    print("%-5s %s" % (level, text))


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def main():
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(ROOT, ".env"))
    except ImportError:
        add("WARN", "python-dotenv not installed - .env was not read")
    from backend.security import startup
    fatal, warn = startup.problems()
    for f in fatal:
        add("FAIL", f)
    for w in warn:
        add("WARN", w)
    if not fatal and not warn:
        add("PASS", "configuration (debug, SECRET_KEY, teacher password, HTTPS) looks safe")
    for name in ("database.db", ".env", ".secret_key"):
        p = os.path.join(ROOT, name)
        if os.path.exists(p):
            m = mode(p)
            add("PASS" if not (m & 0o077) else "WARN", "%s permissions %s%s" % (name, oct(m), "" if not (m & 0o077) else "  -> run: chmod 600 " + name))
    for d in ("uploads", "backups", "logs"):
        p = os.path.join(ROOT, d)
        if os.path.isdir(p):
            m = mode(p)
            add("PASS" if not (m & 0o007) else "WARN", "%s/ permissions %s" % (d, oct(m)))
    if os.path.isdir(os.path.join(ROOT, ".git")):
        out = subprocess.run(["git", "ls-files", ".env", ".secret_key", "database.db"], capture_output=True, text=True, cwd=ROOT).stdout.split()
        add("FAIL" if out else "PASS", "secret files tracked by git: %s" % (", ".join(out) or "none"))
    sc = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "scan_secrets.py")], capture_output=True, text=True, cwd=ROOT)
    add("PASS" if sc.returncode == 0 else "FAIL", "secret scan: " + (sc.stdout.strip().splitlines() or ["?"])[-1])
    reqs = open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8").read()
    add("PASS" if "argon2-cffi" in reqs else "WARN", "argon2-cffi listed in requirements.txt (Argon2id password hashing)")
    try:
        import argon2  # noqa: F401
        add("PASS", "argon2-cffi installed")
    except ImportError:
        add("WARN", "argon2-cffi NOT installed here: passwords fall back to scrypt until you run pip install -r requirements.txt")
    if "--audit" in sys.argv:
        ignore = []
        try:
            for line in open(os.path.join(ROOT, "SECURITY_ACCEPTED_VULNS.txt"), encoding="utf-8"):
                if line.strip() and not line.startswith("#"):
                    ignore += ["--ignore-vuln", line.split("|")[0].strip()]
        except OSError:
            pass
        r = subprocess.run([sys.executable, "-m", "pip_audit", "-r", "requirements.txt"] + ignore, capture_output=True, text=True)
        tail = (r.stdout + r.stderr).strip().splitlines()
        add("PASS" if r.returncode == 0 else "FAIL", "pip-audit: " + (tail[-1] if tail else "no output"))
    print("\nSummary: %d PASS, %d WARN, %d FAIL" % tuple(sum(1 for l, _ in results if l == k) for k in ("PASS", "WARN", "FAIL")))
    return 1 if any(l == "FAIL" for l, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main())

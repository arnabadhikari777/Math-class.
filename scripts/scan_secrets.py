#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Find secrets that must never be committed.  python scripts/scan_secrets.py [--staged]
Exit code 1 when something is found. Output shows file:line and the KIND of secret only - never the value.
Use it as a git pre-commit hook:  cp scripts/scan_secrets.py .git/hooks/pre-commit-scan && echo 'python scripts/scan_secrets.py --staged' >> .git/hooks/pre-commit"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES = [
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_\-]{30,}")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("URL with embedded password", re.compile(r"(?i)\b(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|redis|cloudinary|amqp)://[^\s/:@\"']+:[^\s/@\"']+@")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("Assigned secret", re.compile(r"(?i)^\s*(?:export\s+)?(?:[A-Z0-9_]*(?:SECRET|PASSWORD|API_KEY|TOKEN|PRIVATE_KEY)[A-Z0-9_]*)\s*=\s*['\"]?([^\s'\"#]{8,})")),
]
PLACEHOLDER = re.compile(r"(?i)(change|your[_-]|example|placeholder|xxxx|dummy|test|sample|\.\.\.|<|\$\{|not[_-]?set|replace|secret_key_here|0000)")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "backups", "uploads", "logs", "target", "dist"}
SKIP_FILES = {".env.example", "scan_secrets.py"}
SKIP_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".woff", ".woff2", ".ttf", ".zip", ".db", ".lock", ".mp4")


def tracked_or_all(staged):
    if staged:
        out = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"], capture_output=True, text=True, cwd=ROOT).stdout
        return [os.path.join(ROOT, p) for p in out.splitlines() if p]
    files = []
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in SKIP_DIRS]
        files += [os.path.join(dp, f) for f in fn]
    return files


def _is_test_file(rel):
    r = rel.replace("\\", "/")
    base = os.path.basename(r)
    return ("/tests/" in "/" + r or base.startswith("test_") or base.endswith("_test.go") or base == "conftest.py"
            or "/conformance/" in r or "fixtures" in r.split("/"))


def scan(paths):
    hits = []
    for path in paths:
        name = os.path.basename(path)
        rel = os.path.relpath(path, ROOT)
        if _is_test_file(rel) and name not in (".env", ".secret_key"):
            continue                                  # fixtures use fake values on purpose
        if name in SKIP_FILES or name.endswith(SKIP_EXT) or not os.path.isfile(path):
            continue
        if name == ".env" or (name.startswith(".env.") and name != ".env.example") or name in (".secret_key", "database.db"):
            hits.append((rel, 0, "file that must stay out of git (%s)" % name)); continue
        try:
            text = open(path, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if len(line) > 2000:
                continue
            for kind, rx in RULES:
                m = rx.search(line)
                if not m:
                    continue
                if kind == "Assigned secret":
                    value = m.group(1)
                    if PLACEHOLDER.search(value) or PLACEHOLDER.search(line) or "os.environ" in line or "getenv" in line or "(" in value:
                        continue
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.\[\]]*,?", value) or line.lstrip().startswith(("#", "//", "*")):
                        continue                      # a variable / attribute name or a comment, not a literal secret
                elif PLACEHOLDER.search(m.group(0)):
                    continue
                if rel.startswith("tests" + os.sep) and kind in ("URL with embedded password",):
                    continue
                hits.append((rel, i, kind))
    return hits


def main():
    hits = scan(tracked_or_all("--staged" in sys.argv))
    for rel, line, kind in hits:
        print("%s:%s  %s" % (rel, line or "-", kind))
    print("\n%d finding(s)." % len(hits) if hits else "No secrets found.")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Mints a launch token with Math Class's OWN signer (backend/services/hybrid_sso.py, unmodified).

Used by the integration tests to prove that tokens produced by the real Math Class code are accepted by the new Go
backend (single sign-on compatibility). Configuration comes from the environment, exactly as in Math Class:
HYBRID_FRONTEND_URL, HYBRID_API_URL, HYBRID_SSO_SECRET (32+), HYBRID_SSO_ISSUER, HYBRID_SSO_AUDIENCE, HYBRID_TEACHER_ID,
HYBRID_TEACHER_NAME. Prints one token per requested count (argv[1], default 1), one per line.
"""
import os
import sys
from pathlib import Path

MATH_CLASS_ROOT = Path(__file__).resolve().parents[2]  # <repo>/  (the folder that contains backend/ and hybrid-question-maker/)
sys.path.insert(0, str(MATH_CLASS_ROOT))
os.environ.setdefault("HYBRID_FRONTEND_URL", "https://hqm-web.example.test")
os.environ.setdefault("HYBRID_API_URL", "https://hqm-api.example.test")

from backend.services.hybrid_sso import make_launch_token  # noqa: E402

if __name__ == "__main__":
    for _ in range(int(sys.argv[1]) if len(sys.argv) > 1 else 1):
        print(make_launch_token())

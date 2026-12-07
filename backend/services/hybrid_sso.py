# -*- coding: utf-8 -*-
"""Signed, short-lived, single-use launch token for Hybrid Question Maker (single sign-on).

Format: a compact HS256 JWT built with the standard library. Claims: iss, aud, sub, name, typ="launch", iat, exp (60 s), jti.
Hybrid verifies the signature, issuer, audience, lifetime and remembers the jti, so a token works exactly once.
Only the SHARED SECRET signs; it never reaches a browser or a template.
"""
import base64
import hashlib
import hmac
import json
import secrets
import time

from backend import config

LAUNCH_SECONDS = 60


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_launch_token(now=None):
    if not config.HYBRID_ENABLED:
        raise RuntimeError("Hybrid Question Maker is not configured")
    now = int(now if now is not None else time.time())
    claims = {"iss": config.HYBRID_SSO_ISSUER, "aud": config.HYBRID_SSO_AUDIENCE, "sub": config.HYBRID_TEACHER_ID,
              "name": config.HYBRID_TEACHER_NAME, "typ": "launch", "iat": now, "exp": now + LAUNCH_SECONDS,
              "jti": secrets.token_urlsafe(18)}
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    sig = hmac.new(config.HYBRID_SSO_SECRET.encode(), (head + "." + body).encode(), hashlib.sha256).digest()
    return head + "." + body + "." + _b64(sig)

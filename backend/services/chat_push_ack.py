# -*- coding: utf-8 -*-
"""Signed "this device received the push" token. It travels INSIDE the encrypted push payload, names one message and one
recipient, can only do one thing (sent -> delivered) and expires. Signed with a key derived from the site's secret."""
import hashlib
import hmac
import time

from backend.core import app


def _sig(body):
    key = hmac.new(str(app.secret_key).encode("utf-8"), b"chat-push-ack", hashlib.sha256).digest()
    return hmac.new(key, body.encode("ascii"), hashlib.sha256).hexdigest()


def make(student_id, message_id, ttl):
    body = "%d.%d.%d" % (student_id, message_id, int(time.time()) + int(ttl) + 86400)
    return "%s.%s" % (body, _sig(body))


def read(token):
    """(student_id, message_id) or None."""
    try:
        if not isinstance(token, str) or len(token) > 200 or not token.isascii():
            return None
        body, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, _sig(body)):
            return None
        sid, mid, exp = (int(x) for x in body.split("."))
        return (sid, mid) if exp >= time.time() else None
    except ValueError:
        return None

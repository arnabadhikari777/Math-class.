# -*- coding: utf-8 -*-
"""Signed opaque identifiers for URLs  -  DEFENCE IN DEPTH ONLY.

``/doubts/17`` can become ``/doubts/AAAAAAAAABEhJ2w3pP5Q`` so that sequential database ids are not advertised in links,
referrers and screenshots, and so that a guessed or edited id is rejected before the database is even asked.

IMPORTANT: a token is NOT authorisation. Every route that uses one still checks, on the server, that the logged-in user
owns / may see the object (see the IDOR tests). Tokens are bound to a purpose ("doubt", ...), so a token made for one kind
of object is useless for another. Old plain-number links (saved in notifications, bookmarks) keep working while
OPAQUE_IDS_ACCEPT_LEGACY=1 (default); set it to 0 to accept tokens only.
"""
import base64
import hashlib
import hmac
import os
import struct

from werkzeug.routing import BaseConverter, ValidationError

MAC_BYTES = 10
MAX_ID = 2 ** 63 - 1


def _key():
    from backend.core import app
    k = app.secret_key
    return k.encode("utf-8") if isinstance(k, str) else k


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac(kind, payload):
    return hmac.new(_key(), b"opaque-id|" + kind.encode() + b"|" + payload, hashlib.sha256).digest()[:MAC_BYTES]


def encode(kind, number):
    n = int(number)
    if not 0 <= n <= MAX_ID:
        raise ValueError("id out of range")
    payload = struct.pack(">Q", n)
    return _b64(payload + _mac(kind, payload))


def decode(kind, token):
    """-> int, or None when the token is malformed, for another purpose, or has been altered."""
    try:
        raw = _unb64(token)
        if len(raw) != 8 + MAC_BYTES:
            return None
        payload, mac = raw[:8], raw[8:]
        if not hmac.compare_digest(mac, _mac(kind, payload)):
            return None
        n = struct.unpack(">Q", payload)[0]
        return n if n <= MAX_ID else None
    except Exception:
        return None


def accept_legacy():
    return os.environ.get("OPAQUE_IDS_ACCEPT_LEGACY", "1").strip().lower() not in ("0", "false", "no", "off")


class SignedIdConverter(BaseConverter):
    """``<sid("doubt"):doubt_id>`` - the view receives a plain int; ``url_for`` produces the signed token."""
    regex = r"(?:[0-9]{1,19}|[A-Za-z0-9_\-]{24,32})"

    def __init__(self, map, kind="id"):
        super().__init__(map)
        self.kind = str(kind)

    def to_python(self, value):
        if value.isdigit():
            n = int(value)
            if not accept_legacy() or n > MAX_ID:
                raise ValidationError()
            return n
        n = decode(self.kind, value)
        if n is None:
            raise ValidationError()
        return n

    def to_url(self, value):
        return encode(self.kind, value)

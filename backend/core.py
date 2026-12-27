# -*- coding: utf-8 -*-
"""Creates the one Flask ``app`` object and applies its base configuration.

Every other module does ``from backend.core import app``.
"""
import os
import secrets
from datetime import timedelta

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from backend.config import (
    BASE_DIR, DEBUG_MODE, FORCE_HTTPS, MAX_CONTENT_LENGTH, PASS_PERCENTAGE,
    STATIC_FOLDER, UPLOAD_FOLDER,
)

# root_path = project root, so templates/ and static/ stay at the top level.
app = Flask(__name__, root_path=BASE_DIR)


def _load_secret_key():
    """Use SECRET_KEY from env; otherwise create + reuse a random key file
    (never fall back to a publicly known default)."""
    key = os.environ.get("SECRET_KEY", "").strip()
    if key and key != "CHANGE_THIS_TO_A_RANDOM_SECRET_KEY_1234567890":
        return key
    path = os.path.join(BASE_DIR, ".secret_key")
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as fh:
                saved = fh.read().strip()
            if saved:
                return saved
        new_key = secrets.token_hex(32)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(new_key)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return new_key
    except OSError:
        return secrets.token_hex(32)


app.secret_key = _load_secret_key()


# Every <int:...> in a URL must fit SQLite's 64-bit INTEGER. Without this, /doubts/99999999999999999999 reached the database
# layer and raised OverflowError (an unhandled 500). Now such a number simply does not match any route (404).
from werkzeug.routing import IntegerConverter as _IntegerConverter  # noqa: E402


class _SafeIntConverter(_IntegerConverter):
    def __init__(self, map, fixed_digits=0, min=None, max=None, signed=False):
        super().__init__(map, fixed_digits=fixed_digits, min=min, max=2 ** 63 - 1 if max is None else max, signed=signed)


app.url_map.converters["int"] = _SafeIntConverter

from backend.security.idcodec import SignedIdConverter  # noqa: E402
app.url_map.converters["sid"] = SignedIdConverter           # signed opaque ids (defence in depth, see security/idcodec.py)
# Secret rotation: the OLD keys in SECRET_KEY_FALLBACKS (comma separated) still verify existing session cookies, while
# every new cookie is signed with SECRET_KEY. Needs Flask >= 3.1 (see requirements.txt).
_fallbacks = [k.strip() for k in os.environ.get("SECRET_KEY_FALLBACKS", "").split(",") if k.strip()]
if _fallbacks:
    app.config["SECRET_KEY_FALLBACKS"] = _fallbacks


def _proxy_hops():
    """How many reverse proxies stand in front of the app (PythonAnywhere = 1). 0 = do not trust any forwarded header."""
    try:
        return max(0, min(5, int(os.environ.get("TRUSTED_PROXY_COUNT", "1").strip() or 1)))
    except ValueError:
        return 1


_hops = _proxy_hops()
if _hops:
    # Trust only that many X-Forwarded-For / X-Forwarded-Proto entries; extra entries an attacker adds are ignored.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_hops, x_proto=_hops)
app.config["SESSION_COOKIE_SECURE"] = FORCE_HTTPS and not DEBUG_MODE
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.config["PASS_PERCENTAGE"] = PASS_PERCENTAGE
# Keep users logged in across browser restarts / PWA launches (30 days)
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Upper limits for form parsing (Flask >= 3.1 reads these; older versions ignore them).
app.config["MAX_FORM_MEMORY_SIZE"] = 2 * 1024 * 1024
app.config["MAX_FORM_PARTS"] = 1000

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(STATIC_FOLDER, exist_ok=True)

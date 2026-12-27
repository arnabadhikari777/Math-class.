# -*- coding: utf-8 -*-
"""Teacher credentials are read from .env (re-read when the file changes, no restart needed).

Two ways to configure the password (both keep working):
  TEACHER_PASSWORD=...        the original plain value (still supported, backward compatible)
  TEACHER_PASSWORD_HASH=...   an Argon2id / scrypt hash made with  python scripts/make_teacher_hash.py   (preferred;
                              when set it wins and the plain value is ignored)
Neither value is ever logged. Changing either one ends every existing teacher session (see credential_fingerprint).
"""

import hashlib
import hmac
import os
from pathlib import Path

from backend.config import BASE_DIR
from backend.security import passwords

_cache = {"key": None, "value": ("", "", "")}


def _env_file():
    return Path(BASE_DIR) / ".env"


def _teacher_values():
    """(username, plain_password, password_hash) - env first, then the .env file (cached until the file changes)."""
    path = _env_file()
    try:
        st = path.stat()
        file_key = (st.st_mtime_ns, st.st_size)
    except OSError:
        file_key = None
    env_key = (os.environ.get("TEACHER_USERNAME", ""), os.environ.get("TEACHER_PASSWORD", ""),
               os.environ.get("TEACHER_PASSWORD_HASH", ""))
    key = (file_key, hashlib.sha256(repr(env_key).encode()).hexdigest())
    if _cache["key"] == key:
        return _cache["value"]
    user, pw, pw_hash = env_key
    if file_key is not None:
        try:
            from dotenv import dotenv_values
            vals = dotenv_values(path)
            user = vals.get("TEACHER_USERNAME") or user
            pw = vals.get("TEACHER_PASSWORD") or pw
            pw_hash = vals.get("TEACHER_PASSWORD_HASH") or pw_hash
        except ImportError:
            for line in path.read_text(encoding="utf-8").splitlines():
                k, sep, v = line.partition("=")
                k, v = k.strip(), v.strip().strip("\"'")
                if sep and k == "TEACHER_USERNAME" and v:
                    user = v
                elif sep and k == "TEACHER_PASSWORD" and v:
                    pw = v
                elif sep and k == "TEACHER_PASSWORD_HASH" and v:
                    pw_hash = v
        except Exception:
            pass
    value = ((user or "").strip(), pw or "", (pw_hash or "").strip())
    _cache["key"], _cache["value"] = key, value
    return value


def _teacher_creds():
    """Kept for old callers: (username, plain password). Empty when only a hash is configured."""
    user, pw, _hash = _teacher_values()
    return user, pw


def teacher_configured():
    user, pw, pw_hash = _teacher_values()
    return bool(user and (pw or pw_hash))


def uses_hash():
    return bool(_teacher_values()[2])


def check_teacher_credentials(username, password):
    """Constant-time check. Empty config never matches. A configured hash wins over the plain value."""
    want_user, want_pw, want_hash = _teacher_values()
    if not want_user or not (want_pw or want_hash):
        passwords.dummy_verify(password)
        return False
    user_ok = hmac.compare_digest((username or "").strip().encode("utf-8"), want_user.encode("utf-8"))
    if want_hash:
        pw_ok = passwords.verify_password(want_hash, password or "")
    else:
        pw_ok = hmac.compare_digest((password or "").encode("utf-8"), want_pw.encode("utf-8"))
    return bool(user_ok and pw_ok)


def credential_fingerprint():
    """Opaque stamp of the CURRENT teacher credentials. A teacher session remembers it at login; when the teacher
    username / password / hash in .env changes, the stamp no longer matches and the old session ends."""
    user, pw, pw_hash = _teacher_values()
    if not (user and (pw or pw_hash)):
        return ""
    from backend.core import app
    key = app.secret_key.encode("utf-8") if isinstance(app.secret_key, str) else app.secret_key
    return hmac.new(key, ("%s|%s" % (user, pw_hash or pw)).encode("utf-8"), hashlib.sha256).hexdigest()[:24]

# -*- coding: utf-8 -*-
"""Password hashing: Argon2id for every new / changed password, old hashes keep working.

* New hashes: Argon2id with the OWASP minimum profile (m=19 MiB, t=2, p=1) - light enough for PythonAnywhere's free plan.
* Old hashes (Werkzeug scrypt / pbkdf2, created before this upgrade) still verify. When a student logs in with a correct
  password and the stored hash is not Argon2id, it is re-hashed ONLY when ``PASSWORD_REHASH_ON_LOGIN=1`` is set (default 0, so the code can still be rolled back).
* If ``argon2-cffi`` is not installed the site keeps working with Werkzeug's scrypt and logs ONE warning.
* Plain-text passwords and password hashes are never logged.
"""
import logging
import os
import threading

from werkzeug.security import check_password_hash, generate_password_hash

log = logging.getLogger(__name__)

try:                                           # optional dependency: the site must still start without it
    from argon2 import PasswordHasher
    from argon2 import exceptions as _argon_exc
    _HASHER = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16)
except Exception:                              # pragma: no cover - exercised only when argon2-cffi is absent
    _HASHER = None
    _argon_exc = None

_warned = False
_lock = threading.Lock()
_DUMMY = {}


def _wanted():
    return os.environ.get("PASSWORD_HASHER", "argon2id").strip().lower() or "argon2id"


def argon2_available():
    return _HASHER is not None


def rehash_on_login_enabled():
    return os.environ.get("PASSWORD_REHASH_ON_LOGIN", "0").strip().lower() in ("1", "true", "yes", "on")


def hash_password(password):
    """Hash a password for storage. Never raises for a normal str."""
    global _warned
    if _wanted() == "argon2id" and _HASHER is not None:
        return _HASHER.hash(password)
    if _wanted() == "argon2id" and _HASHER is None and not _warned:
        _warned = True
        log.warning("argon2-cffi is not installed: passwords are hashed with scrypt instead. "
                    "Run `pip install -r requirements.txt` to enable Argon2id.")
    return generate_password_hash(password)


def is_argon2(stored):
    return isinstance(stored, str) and stored.startswith("$argon2")


def verify_password(stored, password):
    """True only for a correct password. Any malformed / unknown hash is simply 'wrong' (and logged once per kind)."""
    if not stored or not isinstance(stored, str) or not isinstance(password, str):
        return False
    try:
        if is_argon2(stored):
            if _HASHER is None:
                log.error("An Argon2 hash exists but argon2-cffi is not installed - install it to let those users log in.")
                return False
            return bool(_HASHER.verify(stored, password))
        return bool(check_password_hash(stored, password))
    except Exception as exc:                   # VerifyMismatchError, InvalidHash, ValueError (unknown method) ...
        expected = ((_argon_exc.VerificationError, _argon_exc.InvalidHashError) if _argon_exc is not None else ())
        if not (expected and isinstance(exc, expected)):
            log.warning("password hash could not be checked (%s)", type(exc).__name__)
        return False


def needs_rehash(stored):
    """True when the stored hash should be replaced by a fresh Argon2id one after a successful login."""
    if not rehash_on_login_enabled() or _HASHER is None or _wanted() != "argon2id":
        return False
    if not is_argon2(stored):
        return True
    try:
        return bool(_HASHER.check_needs_rehash(stored))
    except Exception:
        return False


def dummy_verify(password):
    """Spend the same time as a real check when the account does not exist (stops user-enumeration by timing)."""
    key = _wanted() if _HASHER is not None else "scrypt"
    with _lock:
        stored = _DUMMY.get(key)
        if stored is None:
            stored = _DUMMY[key] = hash_password("dummy-password-for-timing-only")
    verify_password(stored, password if isinstance(password, str) else "")
    return False

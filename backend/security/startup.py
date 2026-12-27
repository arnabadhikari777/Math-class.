# -*- coding: utf-8 -*-
"""Startup checks and file-permission hardening. ``run(app)`` is called once from bootstrap and never crashes the site
for a soft problem; it only refuses to start for a clearly dangerous setting (debug mode on a hosted server)."""
import logging
import os
import stat

from backend.config import BASE_DIR, DEBUG_MODE, FORCE_HTTPS, ConfigurationError, _PRODUCTION_ENV_HINTS

log = logging.getLogger(__name__)
PLACEHOLDERS = {"", "CHANGE_THIS_TO_A_RANDOM_SECRET_KEY_1234567890", "changeme", "secret", "password"}


def _truthy(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def is_hosted(environ=None):
    environ = os.environ if environ is None else environ
    return any(environ.get(k) for k in _PRODUCTION_ENV_HINTS)


def problems(environ=None, debug=None, force_https=None):
    """-> (fatal: list[str], warnings: list[str]). Pure function so tests can try every combination."""
    environ = os.environ if environ is None else environ
    debug = DEBUG_MODE if debug is None else debug
    force_https = FORCE_HTTPS if force_https is None else force_https
    fatal, warn = [], []
    hosted = is_hosted(environ)
    if debug and hosted:
        fatal.append("FLASK_DEBUG is on while this looks like a hosted server (%s). Debug mode exposes an interactive "
                     "console - set FLASK_DEBUG=0." % ", ".join(k for k in _PRODUCTION_ENV_HINTS if environ.get(k)))
    secret = (environ.get("SECRET_KEY") or "").strip()
    if secret in PLACEHOLDERS:
        warn.append("SECRET_KEY is not set - a random key file (.secret_key) is used. Set SECRET_KEY in .env so it is explicit and can be rotated.")
    elif len(secret) < 32:
        warn.append("SECRET_KEY is shorter than 32 characters. Use `python -c \"import secrets; print(secrets.token_hex(32))\"`.")
    tp = environ.get("TEACHER_PASSWORD", "")
    th = environ.get("TEACHER_PASSWORD_HASH", "")
    if tp and not th:
        if len(tp) < 12:
            warn.append("TEACHER_PASSWORD is shorter than 12 characters.")
        warn.append("The teacher password is stored as plain text in .env. Prefer TEACHER_PASSWORD_HASH (python scripts/make_teacher_hash.py).")
    if hosted and not force_https:
        warn.append("FORCE_HTTPS is off on a hosted server. Cookies would travel over plain HTTP.")
    if not debug and hosted and not (environ.get("ALLOWED_HOSTS") or "").strip():
        warn.append("ALLOWED_HOSTS is not set (optional hardening against Host-header attacks).")
    return fatal, warn


def harden_permissions():
    """Owner-only permissions for the database, secrets and private upload folders. Best effort (ignored on Windows)."""
    changed = []
    targets = [(os.path.join(BASE_DIR, n), 0o600) for n in ("database.db", ".env", ".secret_key")]
    targets += [(os.path.join(BASE_DIR, "uploads"), 0o700), (os.path.join(BASE_DIR, "uploads", "chat"), 0o700),
                (os.path.join(BASE_DIR, "uploads", "notes"), 0o700), (os.path.join(BASE_DIR, "logs"), 0o700),
                (os.path.join(BASE_DIR, "backups"), 0o700)]
    for path, mode in targets:
        try:
            if os.path.exists(path) and stat.S_IMODE(os.stat(path).st_mode) != mode:
                os.chmod(path, mode)
                changed.append(os.path.basename(path))
        except OSError:
            pass
    return changed


def run(app=None):
    fatal, warn = problems()
    if fatal:
        raise ConfigurationError("Unsafe configuration refused: " + " | ".join(fatal))
    strict = _truthy("STRICT_STARTUP")
    for w in warn:
        log.warning("security configuration: %s", w)
    if warn and strict:
        raise ConfigurationError("STRICT_STARTUP=1 and the configuration has problems: " + " | ".join(warn))
    changed = harden_permissions()
    if changed:
        log.info("tightened file permissions: %s", ", ".join(changed))
    return warn

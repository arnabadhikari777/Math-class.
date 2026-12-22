# -*- coding: utf-8 -*-
"""All settings and constants in ONE place.

Secrets come from the .env file (copy .env.example to .env). Nothing secret
is hard-coded here.
"""
import logging
import os
import re
from pathlib import Path

# Load .env file if present (for local development)
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass  # python-dotenv not installed; rely on real environment variables

# Project root (the folder that holds app.py, templates/, static/, uploads/, database.db)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "database.db")
UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads", "notes")
STATIC_FOLDER = os.path.join(BASE_DIR, "static")
ALLOWED_EXTENSIONS = {"pdf"}
# Image Library supports up to 10 x 5 MB files per upload batch.
# PDF notes retain their own 15 MB limit in upload_note().
MAX_CONTENT_LENGTH = 55 * 1024 * 1024

EMAIL_ADDRESS = os.environ.get("EMAIL_ADDRESS", "")
EMAIL_APP_PASSWORD = os.environ.get("EMAIL_APP_PASSWORD", "")
EMAIL_SENDER_NAME = os.environ.get("EMAIL_SENDER_NAME", "Unpredictable Class")

OTP_EXPIRY_MINUTES = 10
OTP_MAX_ATTEMPTS = 5            # wrong guesses allowed per OTP before it is burned
RESET_EMAIL_PER_HOUR = 5        # forgot-password OTP requests per email per hour
RESET_COOLDOWN_SECONDS = 60     # minimum gap between two OTP requests for one email
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PASS_PERCENTAGE = 40
SITE_NAME = "Unpredictable Class"

config_log = logging.getLogger(__name__)


def _bool_env(name, default):
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    config_log.warning("%s must be true or false; using %s", name, default)
    return default


def _int_env(name, default, low, high):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        config_log.warning("%s must be a whole number from %d to %d; using %d", name, low, high, default)
        return default
    return value


def _icon_env():
    path = os.environ.get("PUSH_NOTIFICATION_ICON", "").strip()
    default = "/static/icons/icon-192.png"
    if path and (not path.startswith("/static/") or ".." in path or "\\" in path):
        config_log.warning("PUSH_NOTIFICATION_ICON must be a path under /static/; using the default")
        return default
    return path or default


VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
VAPID_CLAIMS_EMAIL = (os.environ.get("VAPID_CLAIMS_EMAIL", "").strip() or EMAIL_ADDRESS.strip()).replace("mailto:", "")
PUSH_ENABLED = bool(_bool_env("PUSH_ENABLED", True) and VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY and VAPID_CLAIMS_EMAIL)

_MAX_TTL = 28 * 86400   # the longest retention browser push services accept
CHAT_PUSH_TTL_SECONDS = _int_env("CHAT_PUSH_TTL_SECONDS", 259200, 60, _MAX_TTL)
ANNOUNCEMENT_PUSH_TTL_SECONDS = _int_env("ANNOUNCEMENT_PUSH_TTL_SECONDS", 259200, 60, _MAX_TTL)
PUSH_DEFAULT_TTL_SECONDS = _int_env("PUSH_DEFAULT_TTL_SECONDS", 259200, 60, _MAX_TTL)
PUSH_RETRY_ENABLED = _bool_env("PUSH_RETRY_ENABLED", True)
PUSH_RETRY_MAX_ATTEMPTS = _int_env("PUSH_RETRY_MAX_ATTEMPTS", 8, 1, 50)
PUSH_RETRY_BASE_DELAY_SECONDS = _int_env("PUSH_RETRY_BASE_DELAY_SECONDS", 60, 1, 86400)
PUSH_RETRY_MAX_DELAY_SECONDS = _int_env("PUSH_RETRY_MAX_DELAY_SECONDS", 3600, 1, 86400)
PUSH_RETRY_BATCH_SIZE = _int_env("PUSH_RETRY_BATCH_SIZE", 50, 1, 500)
PUSH_RETRY_POLL_INTERVAL_SECONDS = _int_env("PUSH_RETRY_POLL_INTERVAL_SECONDS", 30, 5, 3600)
PUSH_SEND_TIMEOUT_SECONDS = _int_env("PUSH_SEND_TIMEOUT_SECONDS", 10, 1, 60)
PUSH_INLINE_BUDGET_SECONDS = _int_env("PUSH_INLINE_BUDGET_SECONDS", 20, 1, 120)
PUSH_JOB_RETENTION_SECONDS = _int_env("PUSH_JOB_RETENTION_SECONDS", 604800, 3600, 90 * 86400)
PUSH_WORKER_MODE = os.environ.get("PUSH_WORKER_MODE", "inline").strip().lower() or "inline"
if PUSH_WORKER_MODE not in ("inline", "external"):
    config_log.warning("PUSH_WORKER_MODE must be inline or external; using inline")
    PUSH_WORKER_MODE = "inline"
CHAT_PUSH_SUPPRESS_WHEN_CHAT_ACTIVE = _bool_env("CHAT_PUSH_SUPPRESS_WHEN_CHAT_ACTIVE", True)
CHAT_PUSH_INCLUDE_MESSAGE_PREVIEW = _bool_env("CHAT_PUSH_INCLUDE_MESSAGE_PREVIEW", False)
PUSH_NOTIFICATION_ICON = _icon_env()
ANNOUNCEMENT_DUPLICATE_WINDOW_SECONDS = _int_env("ANNOUNCEMENT_DUPLICATE_WINDOW_SECONDS", 60, 0, 3600)

# ---- Chat media limits, Clear Chat retention and backup folder ------------------------------------------------------
CHAT_MAX_IMAGE_SIZE_MB = _int_env("CHAT_MAX_IMAGE_SIZE_MB", 10, 1, 25)
CHAT_MAX_VIDEO_SIZE_MB = _int_env("CHAT_MAX_VIDEO_SIZE_MB", 50, 1, 95)
CHAT_CLEAR_RETENTION_DAYS = _int_env("CHAT_CLEAR_RETENTION_DAYS", 30, 1, 365)
# Outside the project folder on purpose, so replacing the project on the server never removes the backups.
CHAT_BACKUP_DIR = os.environ.get("CHAT_BACKUP_DIR", "").strip() or os.path.join(
    os.path.dirname(BASE_DIR), "mathclass_chat_backups")
MAX_CONTENT_LENGTH = max(MAX_CONTENT_LENGTH, (max(CHAT_MAX_IMAGE_SIZE_MB, CHAT_MAX_VIDEO_SIZE_MB) + 5) * 1024 * 1024)

# ---- Chat Status Engine (separate Vercel project: Go presence + Rust receipts) -------------------------------------
# OPTIONAL. When it is off, misconfigured, or Vercel is down, the existing SQLite chat keeps working on its own.
# Only the PUBLIC values (API url, intervals) ever reach the browser; the signing secret never leaves this server.
CHAT_STATUS_REQUESTED = _bool_env("CHAT_STATUS_ENABLED", False)
CHAT_STATUS_API_URL = os.environ.get("CHAT_STATUS_API_URL", "").strip().rstrip("/")
CHAT_STATUS_JWT_SECRET = os.environ.get("CHAT_STATUS_JWT_SECRET", "").strip()
CHAT_STATUS_ISSUER = os.environ.get("CHAT_STATUS_ISSUER", "").strip() or "arnab-math-class"
CHAT_STATUS_AUDIENCE = os.environ.get("CHAT_STATUS_AUDIENCE", "").strip() or "chat-status-engine"
CHAT_STATUS_TOKEN_TTL_SECONDS = _int_env("CHAT_STATUS_TOKEN_TTL_SECONDS", 300, 60, 3600)
CHAT_STATUS_HEARTBEAT_SECONDS = _int_env("CHAT_STATUS_HEARTBEAT_SECONDS", 20, 5, 120)
CHAT_STATUS_ONLINE_WINDOW_SECONDS = _int_env("CHAT_STATUS_ONLINE_WINDOW_SECONDS", 45, 10, 600)
CHAT_STATUS_RECEIPT_POLL_SECONDS = _int_env("CHAT_STATUS_RECEIPT_POLL_SECONDS", 6, 3, 120)
# how long the browser waits for ONE engine call (e.g. a cold Vercel start) before giving up and falling back to the normal chat
CHAT_STATUS_REQUEST_TIMEOUT_SECONDS = _int_env("CHAT_STATUS_REQUEST_TIMEOUT_SECONDS", 8, 2, 30)
CHAT_PUSH_SENDER = os.environ.get("CHAT_PUSH_SENDER", "python").strip().lower() or "python"   # python (default) | rust


def _chat_status_problems():
    problems = []
    if not CHAT_STATUS_API_URL:
        problems.append("CHAT_STATUS_API_URL is missing")
    elif not (CHAT_STATUS_API_URL.startswith("https://")
              or (DEBUG_MODE_EARLY and CHAT_STATUS_API_URL.startswith("http://"))):
        problems.append("CHAT_STATUS_API_URL must start with https://")
    elif "?" in CHAT_STATUS_API_URL or "#" in CHAT_STATUS_API_URL or CHAT_STATUS_API_URL.count("/") > 2:
        problems.append("CHAT_STATUS_API_URL must be only the origin (https://name.vercel.app), without a path")
    if len(CHAT_STATUS_JWT_SECRET) < 32:
        problems.append("CHAT_STATUS_JWT_SECRET must be at least 32 characters")
    return problems


DEBUG_MODE_EARLY = os.environ.get("FLASK_DEBUG", "0").strip().lower() in ("1", "true", "yes")
CHAT_STATUS_PROBLEMS = _chat_status_problems() if CHAT_STATUS_REQUESTED else []
CHAT_STATUS_ENABLED = bool(CHAT_STATUS_REQUESTED and not CHAT_STATUS_PROBLEMS)
if CHAT_STATUS_REQUESTED and CHAT_STATUS_PROBLEMS:
    config_log.error("Chat Status Engine is switched OFF because of invalid settings: %s. Chat keeps working without it.",
                     "; ".join(CHAT_STATUS_PROBLEMS))
if CHAT_PUSH_SENDER not in ("python", "rust"):
    config_log.warning("CHAT_PUSH_SENDER must be python or rust; using python")
    CHAT_PUSH_SENDER = "python"
if CHAT_PUSH_SENDER == "rust" and not CHAT_STATUS_ENABLED:
    config_log.warning("CHAT_PUSH_SENDER=rust needs a working Chat Status Engine; the Python push sender stays active")
    CHAT_PUSH_SENDER = "python"

DEBUG_MODE = os.environ.get("FLASK_DEBUG", "0").strip().lower() in ("1", "true", "yes")
# Redirect http -> https (localhost is always exempt). Set FORCE_HTTPS=0 to disable.
FORCE_HTTPS = os.environ.get("FORCE_HTTPS", "1").strip().lower() not in ("0", "false", "no")

# --- Local development OTP mode ---------------------------------------------------------------------
# LOCAL_OTP_MODE=console  -> no email is sent; the OTP is printed in the terminal that runs Flask.
# Strictly for a developer's own computer. validate_local_otp_mode() runs when the app starts and
# REFUSES to start if the mode is switched on anywhere that is not a local debug run.
LOCAL_OTP_MODE = os.environ.get("LOCAL_OTP_MODE", "").strip().lower()
_PRODUCTION_ENV_HINTS = ("PYTHONANYWHERE_DOMAIN", "PYTHONANYWHERE_SITE", "DYNO", "RENDER", "K_SERVICE",
                         "WEBSITE_SITE_NAME", "VERCEL", "FLY_APP_NAME", "RAILWAY_ENVIRONMENT")


class ConfigurationError(RuntimeError):
    """The configuration is unsafe or invalid; the application must not start."""


def local_otp_console_enabled():
    return LOCAL_OTP_MODE == "console"


def validate_local_otp_mode(mode=None, debug=None, force_https=None, environ=None):
    """Raise ConfigurationError unless LOCAL_OTP_MODE is empty, or 'console' on a local debug run.
    (Arguments exist only so the tests can check every combination without touching the real environment.)"""
    mode = LOCAL_OTP_MODE if mode is None else mode
    debug = DEBUG_MODE if debug is None else debug
    force_https = FORCE_HTTPS if force_https is None else force_https
    environ = os.environ if environ is None else environ
    if mode in ("", "off", "0", "false", "no"):
        return
    if mode != "console":
        raise ConfigurationError("LOCAL_OTP_MODE must be empty or 'console' (got %r)." % mode)
    problems = []
    if not debug:
        problems.append("FLASK_DEBUG=1 is required")
    if force_https:
        problems.append("FORCE_HTTPS=0 is required (a real production site always forces HTTPS)")
    found = [k for k in _PRODUCTION_ENV_HINTS if environ.get(k)]
    if found:
        problems.append("this looks like a hosted/production environment (%s)" % ", ".join(found))
    if problems:
        raise ConfigurationError(
            "LOCAL_OTP_MODE=console is for local development only and was refused: " + "; ".join(problems) +
            ". Remove LOCAL_OTP_MODE from the environment/.env of this server.")




# --- Hybrid Question Maker (separate service on Render) ---------------------------------------------------
# Unpredictable Class never talks to MongoDB and never sees AI keys. It only (1) signs a short-lived, single-use launch token for
# the logged-in teacher and (2) imports the questions the teacher selects into the normal My Questions / test tables.
# The teacher's browser talks to the Hybrid API directly. Everything stays off until all four values are set.
HYBRID_FRONTEND_URL = os.environ.get("HYBRID_FRONTEND_URL", "").strip().rstrip("/")   # e.g. https://hqm-frontend.onrender.com
HYBRID_API_URL = os.environ.get("HYBRID_API_URL", "").strip().rstrip("/")             # e.g. https://hqm-backend.onrender.com
HYBRID_SSO_SECRET = os.environ.get("HYBRID_SSO_SECRET", "").strip()                   # same value as the Hybrid backend, 32+ chars
HYBRID_SSO_ISSUER = os.environ.get("HYBRID_SSO_ISSUER", "math-class").strip() or "math-class"
HYBRID_SSO_AUDIENCE = os.environ.get("HYBRID_SSO_AUDIENCE", "hybrid-question-maker").strip() or "hybrid-question-maker"
HYBRID_TEACHER_ID = os.environ.get("HYBRID_TEACHER_ID", "teacher").strip() or "teacher"
HYBRID_TEACHER_NAME = os.environ.get("HYBRID_TEACHER_NAME", "Teacher").strip() or "Teacher"


def _hybrid_url_ok(url):
    return url.startswith("https://") or (DEBUG_MODE and url.startswith("http://"))


HYBRID_ENABLED = bool(HYBRID_FRONTEND_URL and HYBRID_API_URL and len(HYBRID_SSO_SECRET) >= 32
                      and _hybrid_url_ok(HYBRID_FRONTEND_URL) and _hybrid_url_ok(HYBRID_API_URL))


# --- Google Meet live classes ---------------------------------------------------------------------------
# The teacher connects one Google account; the server then creates a Meet space for every class.
# Secrets stay on the server. See GOOGLE_MEET_SETUP.md.
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
GOOGLE_TOKEN_ENCRYPTION_KEY = os.environ.get("GOOGLE_TOKEN_ENCRYPTION_KEY", "").strip()
GOOGLE_MEET_SCOPE = "https://www.googleapis.com/auth/meetings.space.created"
GOOGLE_OAUTH_SCOPES = os.environ.get("GOOGLE_OAUTH_SCOPES", "").split() or ["openid", "email", GOOGLE_MEET_SCOPE]
GOOGLE_MEET_ACCESS_TYPE = os.environ.get("GOOGLE_MEET_ACCESS_TYPE", "").strip().upper() or "TRUSTED"
if GOOGLE_MEET_ACCESS_TYPE not in ("OPEN", "TRUSTED", "RESTRICTED"):
    config_log.warning("GOOGLE_MEET_ACCESS_TYPE must be OPEN, TRUSTED or RESTRICTED; using TRUSTED")
    GOOGLE_MEET_ACCESS_TYPE = "TRUSTED"
LIVE_CLASS_JOIN_EARLY_MINUTES = _int_env("LIVE_CLASS_JOIN_EARLY_MINUTES", 5, 0, 30)
LIVE_CLASS_TEACHER_NAME = os.environ.get("LIVE_CLASS_TEACHER_NAME", "").strip() or "Teacher"
# TEST MODE: fake links, Google is never called. Honoured only on a local debug run.
GOOGLE_MEET_MOCK = bool(_bool_env("GOOGLE_MEET_MOCK", False) and DEBUG_MODE
                        and not any(os.environ.get(k) for k in _PRODUCTION_ENV_HINTS))

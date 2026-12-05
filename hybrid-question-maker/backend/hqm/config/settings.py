"""Configuration for Hybrid Question Maker.

* Reads ONLY the variables documented in ``hybrid-question-maker/.env.example``.
* Never reads the Math Class ``.env`` or any Math Class variable.
* Validation errors name the variable and the problem, never the value.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import urlparse

# .../hybrid-question-maker
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"

ENVIRONMENTS = ("development", "testing", "production")
MIN_SECRET_LENGTH = 32
DB_NAME_RE = re.compile(r"^hybrid[A-Za-z0-9_-]{0,32}$")
PLACEHOLDER_PREFIXES = ("change-me", "changeme", "your-", "your_", "replace-me", "example")


class ConfigError(Exception):
    """Invalid or missing configuration. ``problems`` lists every issue found."""

    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__(
            "Hybrid Question Maker configuration is invalid:\n  - "
            + "\n  - ".join(self.problems)
            + "\nSee hybrid-question-maker/.env.example"
        )


def _load_env_file(path: Path) -> None:
    """Load a dotenv file from an explicit path (never searched, never Math Class's)."""
    if not path.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - python-dotenv is a hard requirement
        return
    load_dotenv(path, override=False)


def _bool(value: Optional[str], default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _int(value: Optional[str], default: int, name: str, problems: list, lo: int, hi: int) -> int:
    if value is None or value.strip() == "":
        return default
    try:
        number = int(value)
    except ValueError:
        problems.append(f"{name} must be a whole number")
        return default
    if not lo <= number <= hi:
        problems.append(f"{name} must be between {lo} and {hi}")
        return default
    return number


@dataclass(frozen=True)
class Settings:
    environment: str
    secret_key: str = field(repr=False)
    mongodb_uri: str = field(repr=False)
    database_name: str
    api_base_url: str
    internal_api_secret: str = field(repr=False)
    allowed_origins: tuple = ()
    platform: str = "local"            # local | render | pythonanywhere
    log_level: str = "INFO"
    log_dir: Optional[Path] = None
    mongo_timeout_ms: int = 5000
    db_auto_init: bool = True
    db_allow_nonempty: bool = False
    max_content_length: int = 1024 * 1024

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def secret_values(self) -> tuple:
        """Every value that must never appear in logs or responses."""
        return tuple(v for v in (self.secret_key, self.mongodb_uri, self.internal_api_secret) if v)

    def redacted(self) -> dict:
        """Safe summary for diagnostics (CLI print-config)."""
        return {
            "environment": self.environment,
            "platform": self.platform,
            "database_name": self.database_name,
            "api_base_url": self.api_base_url,
            "allowed_origins": list(self.allowed_origins),
            "log_level": self.log_level,
            "log_dir": str(self.log_dir) if self.log_dir else None,
            "mongo_timeout_ms": self.mongo_timeout_ms,
            "db_auto_init": self.db_auto_init,
            "secret_key": "set" if self.secret_key else "MISSING",
            "mongodb_uri": "set" if self.mongodb_uri else "MISSING",
            "internal_api_secret": "set" if self.internal_api_secret else "MISSING",
        }

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None, env_file: Optional[Path] = None) -> "Settings":
        """Build settings from the environment (after loading the Hybrid .env file).

        Pass ``env`` (a mapping) in tests to avoid touching ``os.environ`` / the file system.
        """
        if env is None:
            explicit = os.environ.get("HYBRID_ENV_FILE")
            _load_env_file(Path(explicit) if explicit else (env_file or DEFAULT_ENV_FILE))
            env = os.environ
        get = lambda name, default="": (env.get(name) or default).strip()  # noqa: E731
        problems: list = []

        environment = get("HYBRID_ENV", "production").lower()
        if environment not in ENVIRONMENTS:
            problems.append(f"HYBRID_ENV must be one of {', '.join(ENVIRONMENTS)}")
            environment = "production"
        production = environment == "production"

        def secret(name: str) -> str:
            value = get(name)
            if not value:
                problems.append(f"{name} is missing (required)")
                return ""
            if value.lower().startswith(PLACEHOLDER_PREFIXES):
                problems.append(f"{name} still contains a placeholder value")
                return ""
            if len(value) < MIN_SECRET_LENGTH:
                problems.append(f"{name} must be at least {MIN_SECRET_LENGTH} characters")
                return ""
            return value

        secret_key = secret("HYBRID_SECRET_KEY")
        internal_secret = secret("INTERNAL_API_SECRET")
        if secret_key and secret_key == internal_secret:
            problems.append("INTERNAL_API_SECRET must differ from HYBRID_SECRET_KEY")

        mongodb_uri = get("HYBRID_MONGODB_URI")
        if not mongodb_uri:
            problems.append("HYBRID_MONGODB_URI is missing (required)")
        elif not mongodb_uri.startswith(("mongodb://", "mongodb+srv://")):
            problems.append("HYBRID_MONGODB_URI must start with mongodb:// or mongodb+srv://")
            mongodb_uri = ""

        database_name = get("HYBRID_DATABASE_NAME")
        if not database_name:
            problems.append("HYBRID_DATABASE_NAME is missing (required)")
        elif not DB_NAME_RE.match(database_name):
            problems.append(
                "HYBRID_DATABASE_NAME must start with 'hybrid' (a database dedicated to this project, "
                "e.g. hybrid_question_maker) and use only letters, digits, _ and -"
            )

        api_base_url = get("HYBRID_API_BASE_URL").rstrip("/")
        if not api_base_url:
            if production:
                problems.append("HYBRID_API_BASE_URL is missing (required in production)")
            else:
                api_base_url = "http://localhost:5001"
        else:
            parsed = urlparse(api_base_url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                problems.append("HYBRID_API_BASE_URL must be a full http(s) URL")
            elif production and parsed.scheme != "https":
                problems.append("HYBRID_API_BASE_URL must use https in production")

        origins = []
        for raw in get("HYBRID_ALLOWED_ORIGINS").split(","):
            origin = raw.strip().rstrip("/")
            if not origin:
                continue
            parsed = urlparse(origin)
            if origin == "*":
                if production:
                    problems.append("HYBRID_ALLOWED_ORIGINS must not contain * in production")
                    continue
            elif parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.path:
                problems.append(f"HYBRID_ALLOWED_ORIGINS entry is not a valid origin (scheme://host[:port]): {origin[:60]}")
                continue
            origins.append(origin)

        platform = get("HYBRID_DEPLOY_TARGET").lower()
        if platform not in ("", "local", "render", "pythonanywhere"):
            problems.append("HYBRID_DEPLOY_TARGET must be local, render or pythonanywhere")
            platform = ""
        if not platform:  # auto-detect from variables the hosts set themselves
            if env.get("RENDER"):
                platform = "render"
            elif env.get("PYTHONANYWHERE_DOMAIN") or env.get("PYTHONANYWHERE_SITE"):
                platform = "pythonanywhere"
            else:
                platform = "local"

        log_level = get("HYBRID_LOG_LEVEL", "INFO").upper()
        if log_level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            problems.append("HYBRID_LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")
            log_level = "INFO"
        log_dir_raw = get("HYBRID_LOG_DIR")
        log_dir = None
        if log_dir_raw:
            log_dir = Path(log_dir_raw)
            if not log_dir.is_absolute():
                log_dir = PROJECT_ROOT / log_dir

        timeout = _int(env.get("HYBRID_MONGO_TIMEOUT_MS"), 5000, "HYBRID_MONGO_TIMEOUT_MS", problems, 200, 60000)

        if problems:
            raise ConfigError(problems)
        return cls(
            environment=environment,
            secret_key=secret_key,
            mongodb_uri=mongodb_uri,
            database_name=database_name,
            api_base_url=api_base_url,
            internal_api_secret=internal_secret,
            allowed_origins=tuple(origins),
            platform=platform,
            log_level=log_level,
            log_dir=log_dir,
            mongo_timeout_ms=timeout,
            db_auto_init=_bool(env.get("HYBRID_DB_AUTO_INIT"), True),
            db_allow_nonempty=_bool(env.get("HYBRID_DB_ALLOW_NONEMPTY"), False),
        )

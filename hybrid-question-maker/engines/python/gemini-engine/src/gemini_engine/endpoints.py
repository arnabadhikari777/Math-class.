"""Where an API key may be sent. This is the ONLY place that decides it.

Every provider talks to one fixed, official HTTPS endpoint. An environment variable (``AI_<PROVIDER>_BASE_URL``) may redirect a
provider to a local fake server for tests, and ONLY when all of this holds:

  * ``HYBRID_ENV`` is ``development`` or ``testing`` (an unset or any other value means production, the strict mode);
  * the URL is parsed with a real URL parser (never ``startswith``) and its host is EXACTLY ``localhost``, ``127.0.0.1`` or ``::1``;
  * it carries no user-info (``user:pass@``), no query, no fragment, no whitespace / control characters / backslashes and
    uses http or https.

So ``http://localhost.attacker.example``, ``http://127.0.0.1.attacker.example`` and ``http://localhost@evil.example`` are all
refused, and in production the override is ignored altogether. A refused override never stops the engine: the official endpoint is
used and the reason is reported (without any secret) in the health report.

``request_url_allowed`` is a second, independent check that the HTTP client runs on the final URL right before a key is sent.
"""
from __future__ import annotations

import re
from typing import Mapping, Optional, Tuple
from urllib.parse import urlsplit

OFFICIAL_BASE = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openai": "https://api.openai.com/v1",
    "groq": "https://api.groq.com/openai/v1",
}
OFFICIAL_HOSTS = frozenset(urlsplit(u).hostname for u in OFFICIAL_BASE.values())  # derived: one table, one source of truth
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
NON_PRODUCTION_ENVS = frozenset({"development", "testing"})

_FORBIDDEN_CHARS = re.compile(r"[\x00-\x20\x7f\\\u0080-\U0010ffff]")  # control, space, backslash, anything non-ASCII
_PATH = re.compile(r"^(?:/[A-Za-z0-9._~-]+)*/?$")
_MAX_URL = 200


def is_production(env: Mapping[str, str]) -> bool:
    """Unset / unknown HYBRID_ENV is production: the strictest mode (same rule as the Go orchestrator)."""
    return (env.get("HYBRID_ENV") or "production").strip().lower() not in NON_PRODUCTION_ENVS


def normalize_loopback(url: object) -> Optional[str]:
    """-> the normalised URL when ``url`` points at an exact loopback host, else None. Never raises."""
    if not isinstance(url, str) or not url or len(url) > _MAX_URL or _FORBIDDEN_CHARS.search(url):
        return None
    if "?" in url or "#" in url or "@" in url:
        return None
    try:
        p = urlsplit(url)
        port = p.port  # raises ValueError for a non-numeric or out-of-range port
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or p.username is not None or p.password is not None:
        return None
    host = p.hostname  # lower-cased, IPv6 brackets removed, user-info and port stripped
    if host not in LOOPBACK_HOSTS or port == 0:
        return None
    if not _PATH.match(p.path) or any(seg in (".", "..") for seg in p.path.split("/")):
        return None
    netloc = ("[::1]" if host == "::1" else host) + (f":{port}" if port else "")
    return f"{p.scheme}://{netloc}{p.path.rstrip('/')}"


def resolve_base_url(provider: str, env: Mapping[str, str]) -> Tuple[str, Optional[str]]:
    """-> (base url that requests will use, problem or None). The result is always either the official endpoint or an
    exact loopback address permitted by the rules above."""
    official = OFFICIAL_BASE[provider]
    var = f"AI_{provider.upper()}_BASE_URL"
    raw = (env.get(var) or "").strip()
    if not raw:
        return official, None
    if is_production(env):
        return official, f"{var} is ignored in production: the official {provider} endpoint is always used"
    ok = normalize_loopback(raw.rstrip("/"))
    if ok is None:
        return official, f"{var} was refused (only an exact localhost / 127.0.0.1 / ::1 address is accepted): the official endpoint is used"
    return ok, None


def request_url_allowed(url: object, allow_loopback: bool) -> bool:
    """Last line of defence, run on the FINAL url just before a credential is sent."""
    if not isinstance(url, str) or len(url) > 2048 or _FORBIDDEN_CHARS.search(url):
        return False
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError:
        return False
    if p.username is not None or p.password is not None or "@" in p.netloc:
        return False
    host = p.hostname
    if p.scheme == "https" and host in OFFICIAL_HOSTS and port in (None, 443):
        return True
    return bool(allow_loopback and p.scheme in ("http", "https") and host in LOOPBACK_HOSTS)

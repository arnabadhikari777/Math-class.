"""The ONLY module that touches the network (standard library, no third-party HTTP client).

It sends one JSON POST and reports what happened; it never raises, never follows a redirect and never writes a secret anywhere:

  * the target URL is re-validated right before the request (``endpoints.request_url_allowed``): an API key can only leave this
    process towards an official provider host (or, in development / testing, an exact loopback address);
  * redirects are NOT followed. ``urllib`` would re-send custom headers (``Authorization``, ``x-goog-api-key``) to the redirect
    target, so a compromised or misbehaving endpoint could otherwise bounce a key to a third party;
  * only a small allow-list of response headers is kept (rate-limit hints), never anything that could echo a credential.

Provider-specific request building and response interpretation live in ``providers/``.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Dict, Mapping, Optional

from . import endpoints

MAX_BODY_BYTES = 4_000_000
MAX_ERROR_BYTES = 200_000
_KEPT_HEADERS = ("retry-after", "retry-after-ms", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens")

# Kept for older imports / tests: Gemini's official endpoint and default model.
DEFAULT_BASE = endpoints.OFFICIAL_BASE["gemini"]
DEFAULT_MODEL = "gemini-3.5-flash-lite"


class HttpResult:
    """status 0 = network failure / timeout / refused URL (never raises). 3xx are reported as-is (redirects are not followed)."""

    def __init__(self, status: int, body: Optional[Dict[str, Any]], text: str = "", headers: Optional[Dict[str, str]] = None):
        self.status, self.body, self.text, self.headers = status, body, text, headers or {}

    def retry_after_s(self) -> Optional[float]:
        """Seconds the provider asked us to wait (Retry-After), capped at one hour; None when absent / unusable."""
        v = self.headers.get("retry-after")
        if v is not None:
            try:
                return max(0.0, min(3600.0, float(v.strip())))
            except ValueError:
                pass
        ms = self.headers.get("retry-after-ms")
        if ms is not None:
            try:
                return max(0.0, min(3600.0, float(ms.strip()) / 1000.0))
            except ValueError:
                pass
        return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401 - urllib hook
        return None  # the 3xx answer is raised as HTTPError and reported; the credentials stay here


_OPENER = urllib.request.build_opener(_NoRedirect)


def _parse(raw: str, status: int, headers: Dict[str, str]) -> HttpResult:
    try:
        body = json.loads(raw)
        return HttpResult(status, body if isinstance(body, dict) else None, raw[:500], headers)
    except ValueError:
        return HttpResult(status, None, raw[:500], headers)


def _kept(h: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        for k in _KEPT_HEADERS:
            v = h.get(k)
            if isinstance(v, str):
                out[k] = v[:64]
    except Exception:  # noqa: BLE001 - header access must never break a request
        return {}
    return out


def post_json(url: str, headers: Mapping[str, str], payload: dict, timeout: float, allow_loopback: bool = False) -> HttpResult:
    """POST JSON. -> HttpResult; status 0 means the request could not be made / completed (and never includes a reason that could hold a secret)."""
    if not endpoints.request_url_allowed(url, allow_loopback):
        return HttpResult(0, None, "")
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json", **dict(headers)})
    try:
        with _OPENER.open(req, timeout=timeout) as r:  # nosec B310 - the URL was validated above
            raw = r.read(MAX_BODY_BYTES).decode("utf-8", "replace")
            status, hdrs = r.status, _kept(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read(MAX_ERROR_BYTES).decode("utf-8", "replace")
        status, hdrs = e.code, _kept(e.headers)
    except Exception:  # noqa: BLE001 - timeouts, DNS, TLS, connection reset ...
        return HttpResult(0, None, "")
    return _parse(raw, status, hdrs)


# ---------------------------------------------------------------------------------------------------------- compatibility

def base_url(env: Mapping[str, str]) -> str:
    """Gemini's base URL for ``env`` (see endpoints.resolve_base_url for the rules)."""
    return endpoints.resolve_base_url("gemini", env)[0]


_SECRETISH = re.compile(r"(?i)(sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{8,}|gsk_[A-Za-z0-9]{8,}|bearer\s+\S+)")


def error_message(res: HttpResult) -> str:
    """The provider's error text, shortened and with anything that looks like a credential masked (for classification only)."""
    b = res.body or {}
    err = b.get("error") if isinstance(b, dict) else None
    msg = ""
    if isinstance(err, dict):
        msg = str(err.get("message") or "")
    elif isinstance(err, str):
        msg = err
    else:
        msg = res.text or ""
    return _SECRETISH.sub("[hidden]", msg)[:300]

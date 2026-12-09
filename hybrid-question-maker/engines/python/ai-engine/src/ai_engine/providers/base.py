"""Provider adapter contract. Provider-specific code lives only in this package; question logic never imports it."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


_BAD_KEY_WORDS = ("api key not valid", "api_key_invalid", "invalid api key", "incorrect api key", "invalid x-api-key", "api key expired", "api key was reported as leaked")
_CONFIG_WORDS = ("responsejsonschema", "response_json_schema", "responseschema", "response_schema", "responsemimetype", "response_mime_type",
                 "thinkingconfig", "thinking_config", "thinkinglevel", "thinking_level", "thinkingbudget", "unknown name", "cannot find field",
                 "generationconfig", "generation_config", "json mode", "structured output")
_QUOTA_WORDS = ("quota", "resource_exhausted", "credit balance", "billing", "insufficient_quota", "exceeded your current", "rate limit")


# Anything that looks like a credential is removed from provider text before it is stored or returned.
_SECRET_RX = re.compile(r"(AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{16,}|Bearer\s+[0-9A-Za-z._\-]{12,}|key=[0-9A-Za-z_\-]{12,})")


def scrub(text: Any, limit: int = 240) -> str:
    """Short, credential-free provider text that is safe to show under "Technical details"."""
    return _SECRET_RX.sub("[hidden]", " ".join(str(text or "").split()))[:limit]


class ProviderError(Exception):
    """A provider problem. `diagnostics` carries only non-secret facts (HTTP status, finish reason, token counts ...)."""

    def __init__(self, code: str, message: str, retryable: bool = False, diagnostics: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable
        self.diagnostics: Dict[str, Any] = dict(diagnostics or {})


@dataclass
class Completion:
    text: str
    model: str
    usage: Dict[str, int] = field(default_factory=dict)   # raw provider counters; EMPTY when the provider reported none
    diagnostics: Dict[str, Any] = field(default_factory=dict)


def normalize_usage(raw: Dict[str, int]) -> Dict[str, Any]:
    """Common token vocabulary for every provider. A counter the provider did not report is ABSENT (None), never 0:
    "unavailable" and "zero tokens" are different facts."""
    def pick(*names):
        for n in names:
            v = raw.get(n)
            if isinstance(v, int) and not isinstance(v, bool):
                return v
        return None
    out = {"input_tokens": pick("promptTokenCount", "prompt_tokens", "input_tokens"),
           "output_tokens": pick("candidatesTokenCount", "completion_tokens", "output_tokens"),
           "thinking_tokens": pick("thoughtsTokenCount", "reasoning_tokens"),
           "cached_tokens": pick("cachedContentTokenCount", "cached_tokens", "cache_read_input_tokens"),
           "total_tokens": pick("totalTokenCount", "total_tokens")}
    if out["total_tokens"] is None and out["input_tokens"] is not None and out["output_tokens"] is not None:
        out["total_tokens"] = out["input_tokens"] + out["output_tokens"] + (out["thinking_tokens"] or 0)
    out["available"] = any(v is not None for k, v in out.items())
    return out


@dataclass
class ModelInfo:
    id: str
    default: bool = False
    source: str = "config"   # config | live


class Provider:
    name = "base"
    kind = "llm"             # llm | native (native = rule based, handles tasks without prompts)

    def __init__(self, cfg):
        self.cfg = cfg

    def is_configured(self) -> bool:
        return bool(self.cfg.api_key)

    def complete(self, system: str, user: str, model: str, max_tokens: int, temperature: float, timeout_s: float, api_key: Optional[str] = None, schema: Optional[dict] = None) -> Completion:
        raise NotImplementedError

    def live_models(self, timeout_s: float, api_key: Optional[str] = None) -> List[str]:
        raise NotImplementedError

    def _key(self, api_key: Optional[str]) -> str:
        """The key for THIS call (the router picks it from the pool); falls back to the first configured key."""
        return self.cfg.api_key if api_key is None else api_key

    # ---- shared HTTP helper (stdlib only; keys travel in headers, never in URLs or logs) ----
    last_status: Optional[int] = None

    def _http(self, method: str, url: str, headers: Dict[str, str], body: Optional[dict], timeout_s: float) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **headers})
        self.last_status = None
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - scheme validated by config
                self.last_status = getattr(resp, "status", 200)
                raw = resp.read(8 * 1024 * 1024)
        except urllib.error.HTTPError as exc:
            self.last_status = exc.code
            try:
                text = exc.read(4096).decode("utf-8", "replace")
            except Exception:
                text = ""
            raise self._map_http(exc.code, text.lower(), text)
        except TimeoutError:
            raise ProviderError("provider_timeout", f"{self.name} did not answer in time", True)
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError) or "timed out" in str(exc.reason):
                raise ProviderError("provider_timeout", f"{self.name} did not answer in time", True)
            raise ProviderError("provider_unreachable", f"Could not reach {self.name}", True)
        except OSError:
            raise ProviderError("provider_unreachable", f"Could not reach {self.name}", True)
        try:
            out = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise ProviderError("provider_bad_response", f"{self.name} returned a non-JSON body", True, {"http_status": self.last_status})
        if not isinstance(out, dict):
            raise ProviderError("provider_bad_response", f"{self.name} returned an unexpected body", True, {"http_status": self.last_status})
        return out

    @staticmethod
    def _error_detail(raw: str) -> Dict[str, Any]:
        """The provider's own short error status/message (Google: {"error": {"status": "INVALID_ARGUMENT", "message": ...}}),
        credential-scrubbed and cut short. Never the request body."""
        try:
            e = json.loads(raw).get("error") if raw else None
        except (ValueError, AttributeError):
            e = None
        if isinstance(e, dict):
            return {"provider_status": scrub(e.get("status") or e.get("type") or e.get("code"), 60), "provider_message": scrub(e.get("message"), 240)}
        return {}

    def _map_http(self, status: int, body: str = "", raw: str = "") -> ProviderError:
        # Some providers signal a bad key or an empty quota with HTTP 400, not 401/429 (Gemini: "API key not valid",
        # Anthropic: "credit balance is too low"): the body decides, otherwise key rotation would never trigger.
        diag = {"http_status": status, **self._error_detail(raw)}
        if status in (400, 401, 403) and any(w in body for w in _BAD_KEY_WORDS):
            return ProviderError("provider_auth_failed", f"{self.name} rejected the credentials (HTTP {status})", False, diag)
        if status in (400, 402, 403, 429) and any(w in body for w in _QUOTA_WORDS):
            return ProviderError("provider_rate_limited", f"{self.name} quota or rate limit reached (HTTP {status})", True, diag)
        if status in (401, 403):
            return ProviderError("provider_auth_failed", f"{self.name} rejected the credentials (HTTP {status})", False, diag)
        if status == 429:
            return ProviderError("provider_rate_limited", f"{self.name} rate limit reached", True, diag)
        if status in (404, 410):   # unknown or retired model / wrong base URL: a setting problem, not the teacher's input
            return ProviderError("provider_misconfigured", f"{self.name} does not know this model or address (HTTP {status}); check AI_{self.name.upper()}_DEFAULT_MODEL and the base URL", False, diag)
        # A rejected generationConfig field (schema, MIME type, thinking level ...) is NOT a wrong model: the adapter may
        # retry once without the optional field. Checked before the model words because Google's text mentions "model" too.
        if status == 400 and any(w in body for w in _CONFIG_WORDS):
            return ProviderError("provider_unsupported_config", f"{self.name} rejected an optional request setting (HTTP 400)", False, diag)
        _MODEL_WORDS = ("model", "not found", "not supported", "unsupported", "invalid argument", "is not available", "does not exist", "unknown model")
        if status == 400 and any(w in body for w in _MODEL_WORDS):
            return ProviderError("provider_misconfigured", f"{self.name} rejected the model or request shape (HTTP {status}); check AI_{self.name.upper()}_DEFAULT_MODEL", False, diag)
        if status in (408, 409, 425) or status >= 500:
            return ProviderError("provider_unavailable", f"{self.name} is temporarily unavailable (HTTP {status})", True, diag)
        return ProviderError("provider_bad_request", f"{self.name} rejected the request (HTTP {status})", False, diag)


def check_https(url: str, allow_local: bool = True) -> None:
    if not re.match(r"^https?://", url or ""):
        raise ProviderError("provider_misconfigured", "Provider base URL must start with http:// or https://", False)

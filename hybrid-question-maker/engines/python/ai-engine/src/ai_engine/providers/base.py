"""Provider adapter contract. Provider-specific code lives only in this package; question logic never imports it."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, List, Optional


class ProviderError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.code, self.message, self.retryable = code, message, retryable


@dataclass
class Completion:
    text: str
    model: str
    usage: Dict[str, int] = field(default_factory=dict)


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

    def complete(self, system: str, user: str, model: str, max_tokens: int, temperature: float, timeout_s: float) -> Completion:
        raise NotImplementedError

    def live_models(self, timeout_s: float) -> List[str]:
        raise NotImplementedError

    # ---- shared HTTP helper (stdlib only; keys travel in headers, never in URLs or logs) ----
    def _http(self, method: str, url: str, headers: Dict[str, str], body: Optional[dict], timeout_s: float) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - scheme validated by config
                raw = resp.read(8 * 1024 * 1024)
        except urllib.error.HTTPError as exc:
            raise self._map_http(exc.code)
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
            raise ProviderError("provider_bad_response", f"{self.name} returned a non-JSON body", True)
        if not isinstance(out, dict):
            raise ProviderError("provider_bad_response", f"{self.name} returned an unexpected body", True)
        return out

    def _map_http(self, status: int) -> ProviderError:
        if status in (401, 403):
            return ProviderError("provider_auth_failed", f"{self.name} rejected the credentials (HTTP {status})", False)
        if status == 429:
            return ProviderError("provider_rate_limited", f"{self.name} rate limit reached", True)
        if status in (408, 409, 425) or status >= 500:
            return ProviderError("provider_unavailable", f"{self.name} is temporarily unavailable (HTTP {status})", True)
        return ProviderError("provider_bad_request", f"{self.name} rejected the request (HTTP {status})", False)


def check_https(url: str, allow_local: bool = True) -> None:
    if not re.match(r"^https?://", url or ""):
        raise ProviderError("provider_misconfigured", "Provider base URL must start with http:// or https://", False)

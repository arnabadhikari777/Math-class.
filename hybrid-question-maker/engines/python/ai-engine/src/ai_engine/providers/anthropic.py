"""Anthropic Messages API adapter."""
from __future__ import annotations

from typing import List

from .base import Completion, Provider, ProviderError, check_https


class AnthropicProvider(Provider):
    name = "anthropic"

    def _headers(self):
        return {"x-api-key": self.cfg.api_key, "anthropic-version": "2023-06-01"}

    def complete(self, system, user, model, max_tokens, temperature, timeout_s) -> Completion:
        check_https(self.cfg.base_url)
        body = {"model": model, "max_tokens": max_tokens, "temperature": temperature, "system": system,
                "messages": [{"role": "user", "content": user}]}
        out = self._http("POST", f"{self.cfg.base_url}/v1/messages", self._headers(), body, timeout_s)
        blocks = out.get("content")
        if not isinstance(blocks, list):
            raise ProviderError("provider_bad_response", "anthropic response had no content", True)
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        if not text:
            raise ProviderError("provider_bad_response", "anthropic response had no text block", True)
        usage = out.get("usage") if isinstance(out.get("usage"), dict) else {}
        return Completion(text, str(out.get("model") or model), {k: v for k, v in usage.items() if isinstance(v, int)})

    def live_models(self, timeout_s) -> List[str]:
        check_https(self.cfg.base_url)
        out = self._http("GET", f"{self.cfg.base_url}/v1/models", self._headers(), None, timeout_s)
        return sorted(str(m.get("id")) for m in out.get("data", []) if isinstance(m, dict) and m.get("id"))

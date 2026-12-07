"""Google Gemini generateContent adapter (key sent in a header, never in the URL)."""
from __future__ import annotations

from typing import List

from .base import Completion, Provider, ProviderError, check_https


class GeminiProvider(Provider):
    name = "gemini"

    def _headers(self, api_key=None):
        return {"x-goog-api-key": self._key(api_key)}

    def complete(self, system, user, model, max_tokens, temperature, timeout_s, api_key=None) -> Completion:
        check_https(self.cfg.base_url)
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}}
        out = self._http("POST", f"{self.cfg.base_url}/v1beta/models/{model}:generateContent", self._headers(api_key), body, timeout_s)
        try:
            parts = out["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        except (KeyError, IndexError, TypeError):
            raise ProviderError("provider_bad_response", "gemini response had no candidates", True)
        if not text:
            raise ProviderError("provider_bad_response", "gemini response had no text", True)
        meta = out.get("usageMetadata") if isinstance(out.get("usageMetadata"), dict) else {}
        return Completion(text, model, {k: v for k, v in meta.items() if isinstance(v, int)})

    def live_models(self, timeout_s, api_key=None) -> List[str]:
        check_https(self.cfg.base_url)
        out = self._http("GET", f"{self.cfg.base_url}/v1beta/models", self._headers(api_key), None, timeout_s)
        return sorted(str(m.get("name", "")).removeprefix("models/") for m in out.get("models", []) if isinstance(m, dict) and m.get("name"))

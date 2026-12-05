"""OpenAI-compatible Chat Completions (OpenAI itself, OpenRouter, Groq, Together, Ollama, vLLM, LM Studio ...)."""
from __future__ import annotations

from typing import List

from .base import Completion, Provider, ProviderError, check_https


class OpenAICompatProvider(Provider):
    name = "openai"

    def __init__(self, cfg, name: str = "openai"):
        super().__init__(cfg)
        self.name = name

    def is_configured(self) -> bool:
        # a self-hosted endpoint (compat) may need no key; a base URL is then the requirement
        return bool(self.cfg.base_url) and (bool(self.cfg.api_key) or self.name == "compat")

    def _headers(self):
        return {"Authorization": f"Bearer {self.cfg.api_key}"} if self.cfg.api_key else {}

    def complete(self, system, user, model, max_tokens, temperature, timeout_s) -> Completion:
        check_https(self.cfg.base_url)
        body = {"model": model, "max_tokens": max_tokens, "temperature": temperature,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        out = self._http("POST", f"{self.cfg.base_url}/chat/completions", self._headers(), body, timeout_s)
        try:
            text = out["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("provider_bad_response", f"{self.name} response had no message content", True)
        if not isinstance(text, str):
            raise ProviderError("provider_bad_response", f"{self.name} response content was not text", True)
        usage = out.get("usage") if isinstance(out.get("usage"), dict) else {}
        return Completion(text, str(out.get("model") or model), {k: v for k, v in usage.items() if isinstance(v, int)})

    def live_models(self, timeout_s) -> List[str]:
        check_https(self.cfg.base_url)
        out = self._http("GET", f"{self.cfg.base_url}/models", self._headers(), None, timeout_s)
        return sorted(str(m.get("id")) for m in out.get("data", []) if isinstance(m, dict) and m.get("id"))

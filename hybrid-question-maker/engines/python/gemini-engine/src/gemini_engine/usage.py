"""One log line per provider request with the token counts the provider itself reported (no text, no keys)."""
from __future__ import annotations

import json
import sys
from typing import Any, Optional


def extract(body: Any) -> Optional[dict]:
    if not isinstance(body, dict):
        return None
    if isinstance(body.get("usageMetadata"), dict):        # Gemini
        u = body["usageMetadata"]
        names = {"input": "promptTokenCount", "output": "candidatesTokenCount", "thinking": "thoughtsTokenCount", "total": "totalTokenCount"}
    elif isinstance(body.get("usage"), dict):              # OpenAI / Groq
        u = body["usage"]
        names = {"input": "prompt_tokens", "output": "completion_tokens", "total": "total_tokens"}
    else:
        return None
    out = {k: u[v] for k, v in names.items() if isinstance(u.get(v), int)}
    return out or None


def log(provider: str, model: str, outcome: str, body: Any) -> None:
    tokens = extract(body)
    if tokens:
        print(json.dumps({"event": "ai_token_usage", "provider": provider, "model": model, "outcome": outcome, **tokens}),
              file=sys.stderr, flush=True)

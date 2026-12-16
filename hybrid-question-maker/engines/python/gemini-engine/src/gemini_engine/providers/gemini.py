"""Google Gemini adapter (Generative Language REST API, ``models/<model>:generateContent``).

Authentication: ``x-goog-api-key`` header (the key is never put in the URL). The model name is part of the URL path, so it is
validated strictly (letters, digits, ``.``, ``_``, ``-``) and URL-quoted. Structured output uses ``responseJsonSchema`` with
``responseMimeType: application/json``; models that reject it are retried with the older ``responseSchema``, then JSON mode, then plain
text (always validated afterwards). ``thinkingConfig`` and ``temperature`` are dropped for models that refuse them.
"""
from __future__ import annotations

import re
from typing import Any, Dict
from urllib.parse import quote

from ..client import HttpResult
from . import base as b

_MODEL = re.compile(r"^[a-z0-9][a-z0-9._-]{2,80}$")


def legacy_response_schema() -> dict:
    """The OpenAPI-subset ``responseSchema`` accepted by older Gemini models."""
    s = {"type": "STRING"}
    return {
        "type": "OBJECT",
        "properties": {
            "question_text": s,
            "options": {"type": "OBJECT", "properties": {k: s for k in "ABCD"}, "required": list("ABCD")},
            "correct_option": {"type": "STRING", "enum": list("ABCD")},
            "explanation": s,
            "check": {"type": "OBJECT", "nullable": True, "properties": {"kind": {"type": "STRING", "enum": ["value", "equation"]},
                                                                           "expression": s, "equation": s, "variable": s}},
        },
        "required": ["question_text", "options", "correct_option", "explanation"],
    }


def extract_text(body: Dict[str, Any]):
    """-> (text, problem): problem is 'blocked' for a safety block, 'empty' / 'truncated' otherwise."""
    if (body.get("promptFeedback") or {}).get("blockReason"):
        return None, "blocked"
    cands = body.get("candidates") or []
    if not cands or not isinstance(cands[0], dict):
        return None, "empty"
    c = cands[0]
    if c.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"):
        return None, "blocked"
    parts = ((c.get("content") or {}).get("parts")) or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought") and isinstance(p.get("text", ""), str))
    if not text.strip():
        return None, "empty"
    if c.get("finishReason") == "MAX_TOKENS":
        return text, "truncated"
    return text, None


def _retry_delay(details: Any):
    """google.rpc.RetryInfo.retryDelay ('37s') from an error's details list."""
    for d in details if isinstance(details, list) else []:
        if isinstance(d, dict) and str(d.get("@type", "")).endswith("RetryInfo"):
            return b.parse_duration(d.get("retryDelay"))
    return None


def _per_day(details: Any) -> bool:
    for d in details if isinstance(details, list) else []:
        if isinstance(d, dict) and str(d.get("@type", "")).endswith("QuotaFailure"):
            for v in d.get("violations") or []:
                text = (str(v.get("quotaId", "")) + str(v.get("quotaMetric", ""))).replace("_", "").lower() if isinstance(v, dict) else ""
                if "perday" in text:
                    return True
    return False


class GeminiAdapter(b.ProviderAdapter):
    name, label, env_prefix = "gemini", "Google Gemini", "GEMINI"
    default_model = "gemini-3.5-flash-lite"
    ladder = (b.MODE_SCHEMA, b.MODE_SCHEMA_LEGACY, b.MODE_JSON, b.MODE_OFF)

    def model_ok(self, model: str) -> bool:
        return bool(_MODEL.fullmatch(model))

    def clean_model(self, model: str) -> str:
        m = model.strip()
        return m[len("models/"):] if m.startswith("models/") else m

    def build(self, base, model, key, instruction, settings, mode, dropped):
        gen: Dict[str, Any] = {"maxOutputTokens": settings.max_output_tokens}
        if settings.temperature is not None and "temperature" not in dropped:
            gen["temperature"] = settings.temperature
        system = instruction["system"]
        if mode == b.MODE_SCHEMA:
            gen["responseMimeType"], gen["responseJsonSchema"] = "application/json", b.question_schema(strict=False)
        elif mode == b.MODE_SCHEMA_LEGACY:
            gen["responseMimeType"], gen["responseSchema"] = "application/json", legacy_response_schema()
        elif mode == b.MODE_JSON:
            gen["responseMimeType"] = "application/json"
            system += b.FORMAT_REMINDER
        else:
            system += b.FORMAT_REMINDER
        if settings.thinking_level and settings.thinking_level != "off" and "thinking" not in dropped:
            gen["thinkingConfig"] = {"thinkingLevel": settings.thinking_level}
        payload = {"systemInstruction": {"parts": [{"text": system}]},
                   "contents": [{"role": "user", "parts": [{"text": instruction["user"]}]}],
                   "generationConfig": gen}
        return b.Prepared(f"{base}/models/{quote(model, safe='')}:generateContent", {"x-goog-api-key": key}, payload)

    def interpret_success(self, body):
        text, problem = extract_text(body)
        if problem == "blocked":
            return b.Outcome(b.BLOCKED)
        if text is None:
            return b.Outcome(b.EMPTY)
        if problem == "truncated":
            return b.Outcome(b.TRUNCATED)
        return b.Outcome(b.OK, text=text)

    def interpret_error(self, res: HttpResult, mode, dropped):
        st, msg = res.status, self.message(res)
        err = (res.body or {}).get("error") if isinstance(res.body, dict) else None
        err = err if isinstance(err, dict) else {}
        details = err.get("details")
        if st == 429 or str(err.get("status", "")).upper() == "RESOURCE_EXHAUSTED":
            retry = res.retry_after_s() or _retry_delay(details)
            daily = _per_day(details) or "per day" in msg or "daily" in msg
            return b.Outcome(b.QUOTA if daily else b.RATE_LIMITED, retry_after=retry)
        if st == 401 or (st == 400 and ("api key" in msg or "api_key" in msg)):  # Gemini answers 400 "API key not valid"
            return b.Outcome(b.AUTH)
        if st == 403:
            return b.Outcome(b.PERMISSION)
        if st == 400:
            if "think" in msg and "thinking" not in dropped:
                return b.Outcome(b.BAD_REQUEST, drop="thinking")  # this model takes no thinking level: retry without it
            if mode != b.MODE_OFF and any(w in msg for w in ("schema", "response_mime", "responsemime", "mime type", "json mode", "application/json")):
                return b.Outcome(b.BAD_REQUEST, drop="structured")
            if "temperature" in msg and "temperature" not in dropped:
                return b.Outcome(b.BAD_REQUEST, drop="temperature")
            return b.Outcome(b.BAD_REQUEST, note="http 400")
        if st == 404:
            return b.Outcome(b.MODEL, note="http 404")
        if self.server_side(st):
            return b.Outcome(b.SERVER, note=f"http {st}")
        return b.Outcome(b.BAD_REQUEST, note=f"http {st}")

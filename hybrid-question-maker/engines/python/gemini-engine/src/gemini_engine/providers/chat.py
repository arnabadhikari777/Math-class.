"""Shared mechanics of OpenAI-style ``/chat/completions`` endpoints (used by the OpenAI and Groq adapters).

Only the request/response SHAPE is shared. Each provider keeps its own adapter class because their behaviour differs: which models
accept a JSON schema, how quota is reported, which parameters are refused, what a refusal looks like.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..client import HttpResult
from . import base as b

_TRY_AGAIN = re.compile(r"try again in ([0-9hms.]+)", re.I)
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{1,100}$")


def retry_from_message(msg: str) -> Optional[float]:
    m = _TRY_AGAIN.search(msg or "")
    return b.parse_duration(m.group(1).rstrip(".")) if m else None


class ChatCompletionsAdapter(b.ProviderAdapter):
    strict_schema = False          # value of json_schema.strict
    schema_name = "hqm_mcq"

    def model_ok(self, model: str) -> bool:
        return bool(_MODEL.fullmatch(model)) and ".." not in model

    # ---- request ----
    def build(self, base, model, key, instruction, settings, mode, dropped):
        system = instruction["system"]
        payload: Dict[str, Any] = {"model": model, "max_completion_tokens": settings.max_output_tokens}
        if mode == b.MODE_SCHEMA:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": self.schema_name, "strict": self.strict_schema, "schema": b.question_schema(strict=True)}}
        elif mode == b.MODE_JSON:
            payload["response_format"] = {"type": "json_object"}   # JSON mode requires the word JSON in the messages
            system += b.FORMAT_REMINDER
        else:
            system += b.FORMAT_REMINDER
        if settings.temperature is not None and "temperature" not in dropped:
            payload["temperature"] = settings.temperature
        if settings.reasoning_effort and "reasoning" not in dropped:
            payload["reasoning_effort"] = settings.reasoning_effort
        payload["messages"] = [{"role": "system", "content": system}, {"role": "user", "content": instruction["user"]}]
        return b.Prepared(f"{base}/chat/completions", {"Authorization": f"Bearer {key}"}, payload)

    # ---- answer ----
    def interpret_success(self, body):
        choices = body.get("choices")
        ch = choices[0] if isinstance(choices, list) and choices else None
        if not isinstance(ch, dict):
            return b.Outcome(b.EMPTY)
        msg = ch.get("message") if isinstance(ch.get("message"), dict) else {}
        if msg.get("refusal") or ch.get("finish_reason") == "content_filter":
            return b.Outcome(b.BLOCKED)
        content = msg.get("content")
        if isinstance(content, list):  # content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict) and isinstance(p.get("text", ""), str))
        if not isinstance(content, str) or not content.strip():
            return b.Outcome(b.EMPTY)
        if ch.get("finish_reason") == "length":
            return b.Outcome(b.TRUNCATED)
        return b.Outcome(b.OK, text=content)

    @staticmethod
    def err(res: HttpResult) -> Dict[str, Any]:
        e = (res.body or {}).get("error") if isinstance(res.body, dict) else None
        return e if isinstance(e, dict) else {}

    def is_daily_or_billing(self, code: str, msg: str) -> bool:
        return False

    def interpret_error(self, res: HttpResult, mode, dropped):
        st, msg = res.status, self.message(res)
        err = self.err(res)
        code, param = str(err.get("code") or "").lower(), str(err.get("param") or "").lower()
        if st == 401 or code == "invalid_api_key":
            return b.Outcome(b.AUTH)
        if st == 403:
            return b.Outcome(b.PERMISSION)
        if st == 404 or code in ("model_not_found", "model_decommissioned"):
            return b.Outcome(b.MODEL, note=f"http {st}")
        if st == 429:
            retry = res.retry_after_s() or retry_from_message(msg)
            return b.Outcome(b.QUOTA if self.is_daily_or_billing(code, msg) else b.RATE_LIMITED, retry_after=retry)
        if st == 400:
            special = self.interpret_400(code, param, msg, mode, dropped)
            if special is not None:
                return special
            if ("temperature" in (param, ) or "temperature" in msg) and "temperature" not in dropped:
                return b.Outcome(b.BAD_REQUEST, drop="temperature")
            if "reasoning" in msg and "reasoning" not in dropped:
                return b.Outcome(b.BAD_REQUEST, drop="reasoning")
            if mode != b.MODE_OFF and any(w in msg for w in ("response_format", "json_schema", "structured", "schema")):
                return b.Outcome(b.BAD_REQUEST, drop="structured")
            return b.Outcome(b.BAD_REQUEST, note="http 400")
        if self.server_side(st):
            return b.Outcome(b.SERVER, note=f"http {st}")
        return b.Outcome(b.BAD_REQUEST, note=f"http {st}")

    def interpret_400(self, code: str, param: str, msg: str, mode: str, dropped: frozenset) -> Optional[b.Outcome]:
        return None

"""Groq adapter (OpenAI-compatible ``https://api.groq.com/openai/v1/chat/completions``, ``Authorization: Bearer``).

Groq is its own adapter, not an alias of OpenAI: JSON-schema output exists only on some models (best-effort, ``strict: false``), so
the default is JSON mode (``json_object``) and the schema mode is opt-in (``AI_GROQ_STRUCTURED=schema``); both are validated by the
shared strict validator afterwards. Daily token / request limits (TPD / RPD) are reported as quota, not as a short rate limit. A 400
``json_validate_failed`` means "the model did not produce valid JSON": it is bad OUTPUT (retried), and the partial text Groq attaches
to that error is never read, stored or logged. Reasoning models may put ``<think>`` blocks in the content; the validator strips them.
"""
from __future__ import annotations

from typing import Optional

from . import base as b
from .chat import ChatCompletionsAdapter


class GroqAdapter(ChatCompletionsAdapter):
    name, label, env_prefix = "groq", "Groq", "GROQ"
    default_model = "llama-3.3-70b-versatile"
    ladder = (b.MODE_SCHEMA, b.MODE_JSON, b.MODE_OFF)
    default_mode = b.MODE_JSON
    strict_schema = False

    def is_daily_or_billing(self, code, msg):
        return "per day" in msg or "(tpd)" in msg or "(rpd)" in msg

    def interpret_400(self, code, param, msg, mode, dropped) -> Optional[b.Outcome]:
        if code == "json_validate_failed":
            return b.Outcome(b.BAD_OUTPUT, note="the model did not produce valid JSON")
        return None

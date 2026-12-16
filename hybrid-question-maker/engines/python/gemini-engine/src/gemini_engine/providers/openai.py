"""OpenAI adapter (Chat Completions, ``POST /v1/chat/completions``, ``Authorization: Bearer``).

Chat Completions remains a fully supported OpenAI API; the Responses API is the newer one. Moving to it later is a change inside
this file only. Structured output uses ``response_format: {type: json_schema, strict: true}`` (all properties required, ``check``
nullable). ``max_completion_tokens`` is used because ``max_tokens`` is deprecated and refused by o-series / reasoning models, which also
refuse a non-default ``temperature``: that parameter is dropped and the request repeated when the model says so. A safety refusal
(``message.refusal``) is reported as blocked, never as a question.
"""
from __future__ import annotations

from . import base as b
from .chat import ChatCompletionsAdapter


class OpenAIAdapter(ChatCompletionsAdapter):
    name, label, env_prefix = "openai", "OpenAI", "OPENAI"
    default_model = "gpt-4.1-mini"
    ladder = (b.MODE_SCHEMA, b.MODE_JSON, b.MODE_OFF)
    default_mode = b.MODE_SCHEMA
    strict_schema = True

    def is_daily_or_billing(self, code, msg):
        # "insufficient_quota" = no credit / billing limit: it will not come back after a minute
        return code == "insufficient_quota" or "exceeded your current quota" in msg or "billing" in msg

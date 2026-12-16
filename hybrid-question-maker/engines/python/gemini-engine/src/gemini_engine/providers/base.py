"""The unified provider interface.

An adapter does exactly what is provider-specific and nothing else:

  build()      -> the HTTP request (URL, authentication header, body) for one attempt
  interpret()  -> what the HTTP answer MEANS, as one of a small set of provider-independent outcome categories

Everything that must be identical for all providers - key rotation, retries and back-off, fallback order, the strict question
validation, normalisation, metadata and the redaction of secrets - lives outside the adapters (``manager.py``, ``validation.py``),
so a new provider is one new file that implements these two methods and is registered in ``providers/__init__.py``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from ..client import HttpResult, error_message

# ---- outcome categories (provider independent) ------------------------------------------------------------------------------
OK = "ok"
RATE_LIMITED = "rate_limited"          # HTTP 429, will recover: park this key briefly
QUOTA = "quota_exhausted"              # daily / billing quota: park this key for a long time
AUTH = "auth_invalid"                  # key rejected (401 / "API key not valid"): disable this key for the process
PERMISSION = "permission_denied"       # HTTP 403 (billing, project, region): long cool-down, never a retry loop
MODEL = "model_not_found"              # model unknown / retired: no key can fix it, the provider is skipped
BAD_REQUEST = "bad_request"            # the provider refused the request itself
BLOCKED = "blocked"                    # safety block / refusal
SERVER = "server_error"                # 5xx, 408, overload: retry with back-off, then rotate
NETWORK = "network"                    # no HTTP answer (timeout, DNS, TLS, refused URL)
BAD_OUTPUT = "bad_output"              # answered, but not with a usable body
EMPTY = "empty"
TRUNCATED = "truncated"                # cut off at the token limit
REDIRECT = "unexpected_redirect"       # redirects are never followed

TRANSIENT = frozenset({SERVER, NETWORK, BAD_OUTPUT, EMPTY, TRUNCATED})

# ---- structured-output ladder: ask for the most constrained format first, step down only if the model rejects it -------------
MODE_SCHEMA, MODE_SCHEMA_LEGACY, MODE_JSON, MODE_OFF = "schema", "schema_legacy", "json", "off"

FORMAT_REMINDER = (
    "\n\nReply with ONE JSON object only (no markdown, no text outside the JSON) with exactly these keys: "
    '"question_text" (string), "options" (an object with the keys "A", "B", "C" and "D", each a string), '
    '"correct_option" ("A", "B", "C" or "D"), "explanation" (string) and "check" (null, or the machine-check object described above).'
)


@dataclass(frozen=True)
class RequestSettings:
    max_output_tokens: int = 8192
    temperature: Optional[float] = 0.9
    thinking_level: Optional[str] = None      # Gemini only
    reasoning_effort: Optional[str] = None    # OpenAI / Groq, optional


@dataclass
class Prepared:
    url: str
    headers: Dict[str, str]
    payload: Dict[str, Any]


@dataclass
class Outcome:
    kind: str
    text: Optional[str] = None
    retry_after: Optional[float] = None
    drop: Optional[str] = None     # a request feature to remove before retrying: "thinking" | "temperature" | "structured" | "reasoning"
    note: str = ""                 # short, secret-free


_DUR = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")


def parse_duration(s: object) -> Optional[float]:
    """'1s', '6m0s', '20ms', '1.5s', '37s' -> seconds; None when it is not a duration."""
    if not isinstance(s, str) or not s.strip():
        return None
    total, pos, t = 0.0, 0, s.strip().lower()
    mult = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
    for m in _DUR.finditer(t):
        if m.start() != pos:
            return None
        total += float(m.group(1)) * mult[m.group(2)]
        pos = m.end()
    return total if pos == len(t) and pos > 0 else None


def question_schema(strict: bool) -> dict:
    """JSON Schema of one question. strict=True follows the rules of OpenAI-style strict structured output: every property is
    required and every object forbids extra keys; the optional ``check`` becomes nullable and its unused fields null."""
    s = {"type": "string"}
    opts = {"type": "object", "properties": {k: s for k in "ABCD"}, "required": list("ABCD")}
    check_props = {"kind": {"type": "string", "enum": ["value", "equation"]}, "expression": s, "equation": s, "variable": s}
    if strict:
        opts["additionalProperties"] = False
        check = {"type": ["object", "null"], "additionalProperties": False, "required": list(check_props),
                 "properties": {"kind": check_props["kind"], **{k: {"type": ["string", "null"]} for k in ("expression", "equation", "variable")}}}
        return {"type": "object", "additionalProperties": False,
                "required": ["question_text", "options", "correct_option", "explanation", "check"],
                "properties": {"question_text": s, "options": opts, "correct_option": {"type": "string", "enum": list("ABCD")},
                               "explanation": s, "check": check}}
    check = {"type": ["object", "null"], "properties": check_props}
    return {"type": "object", "required": ["question_text", "options", "correct_option", "explanation"],
            "properties": {"question_text": s, "options": opts, "correct_option": {"type": "string", "enum": list("ABCD")},
                           "explanation": s, "check": check}}


class ProviderAdapter:
    name = ""
    label = ""
    env_prefix = ""
    default_model = ""
    ladder: Tuple[str, ...] = (MODE_SCHEMA, MODE_JSON, MODE_OFF)
    default_mode = MODE_SCHEMA

    # ---- model names ----
    def model_ok(self, model: str) -> bool:
        raise NotImplementedError

    def clean_model(self, model: str) -> str:
        return model.strip()

    # ---- request ----
    def build(self, base: str, model: str, key: str, instruction: Dict[str, str], settings: RequestSettings, mode: str,
              dropped: frozenset) -> Prepared:
        raise NotImplementedError

    # ---- answer ----
    def interpret(self, res: HttpResult, mode: str, dropped: frozenset) -> Outcome:
        if res.status == 0:
            return Outcome(NETWORK)
        if 300 <= res.status < 400:
            return Outcome(REDIRECT, note=f"http {res.status}")
        if res.status == 200:
            if res.body is None:
                return Outcome(BAD_OUTPUT, note="the answer was not JSON")
            return self.interpret_success(res.body)
        return self.interpret_error(res, mode, dropped)

    def interpret_success(self, body: Dict[str, Any]) -> Outcome:
        raise NotImplementedError

    def interpret_error(self, res: HttpResult, mode: str, dropped: frozenset) -> Outcome:
        raise NotImplementedError

    # ---- helpers for subclasses ----
    @staticmethod
    def message(res: HttpResult) -> str:
        return error_message(res).lower()

    @staticmethod
    def server_side(status: int) -> bool:
        return status >= 500 or status in (408, 409, 425, 529)

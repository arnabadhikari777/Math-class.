"""Operation question.generate: ONE MCQ per request, from any configured AI provider, validated, with key rotation and provider fallback.

Go builds the complete instruction (the teacher never writes any of it); this module is the thin entry point that checks the request
against the contract (shared/contracts/schemas/question-generate-request.schema.json), hands it to the provider manager
(``manager.py``) and reports failures with precise, non-secret error codes:

  ai_not_configured   no provider has a usable API key (missing, rejected, or access denied) (not retryable; details.reason)
  quota_exhausted     every configured provider is at its quota / rate limit               (not retryable now; details.retry_after_s)
  ai_request_rejected the provider(s) refused the request (bad model, safety block)         (not retryable)
  ai_bad_output       the provider(s) answered but never with a valid question             (retryable)
  ai_unavailable      network problems / provider 5xx after retries                         (retryable)

The names below (``generate``, ``pool``, ``requests_made``, ``GenError``, ``validate_question``, ``parse_model_text``) are the engine's
long-standing public API and are kept as they were.
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable, Dict, Mapping, Optional

from . import client as gc
from .keys import KeyPool
from .manager import GenError, Runtime, runtime
from .validation import LETTERS, parse_model_text, validate_check, validate_question  # noqa: F401  (re-exported)


def pool(env: Mapping[str, str] | None = None, fresh: bool = False) -> KeyPool:
    """The Gemini key pool (the long-standing entry point). ``fresh=True`` rebuilds the state of EVERY provider from ``env``."""
    return runtime(env, fresh).states["gemini"].pool


def requests_made() -> int:
    return runtime().total_requests


def check_params(params: Any) -> dict:
    ok = isinstance(params, dict) and params.get("contract") == "question-generate/1"
    ins = params.get("instruction") if ok else None
    ctx = params.get("context") if ok else None
    if not (ok and isinstance(ins, dict) and isinstance(ins.get("system"), str) and isinstance(ins.get("user"), str)
            and isinstance(ctx, dict) and isinstance(ctx.get("difficulty"), int) and not isinstance(ctx.get("difficulty"), bool)):
        raise GenError("invalid_request", "params do not follow the question-generate/1 contract")
    return params


def generate(params: dict, deadline_ms: Optional[int] = None, env: Mapping[str, str] | None = None,
             sleep: Callable[[float], None] = time.sleep, post=gc.post_json) -> Dict[str, Any]:
    params = check_params(params)
    rt = runtime(os.environ if env is None else env)
    return rt.generate(params, deadline_ms, sleep, post)

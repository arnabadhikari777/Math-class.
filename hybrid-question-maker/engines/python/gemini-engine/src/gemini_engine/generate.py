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

import json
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


_REVIEW = """

REVIEW TASK. A draft question for this selection is below. Solve it yourself from scratch and check:
1. it belongs to the selected class AND chapter (not another chapter, not a higher class);
2. the data is consistent and the question is unambiguous;
3. exactly one option is correct and "correct_option" names it.
If every check passes, return the draft with the right "correct_option". If any check fails, return a corrected or completely new
question that passes. Answer with the same JSON format only.

DRAFT (its answer is deliberately hidden):
"""


def generate_reviewed(params: dict, deadline_ms: Optional[int] = None, env: Mapping[str, str] | None = None,
                      sleep: Callable[[float], None] = time.sleep, post=gc.post_json) -> Dict[str, Any]:
    """``generate`` plus a second AI pass that solves the draft independently. ``AI_REVIEW=0`` switches it off.
    A review that cannot run (quota, timeout) keeps the draft, so generation never stops because of it."""
    env = os.environ if env is None else env
    started = time.monotonic()
    draft = generate(params, deadline_ms, env, sleep, post)
    if (env.get("AI_REVIEW") or "1").strip() == "0":
        return draft
    left = None if deadline_ms is None else int(deadline_ms - (time.monotonic() - started) * 1000)
    if left is not None and left < 8000:
        return draft
    q = draft["question"]
    ins = params["instruction"]
    shown = json.dumps({"question_text": q["question_text"], "options": q["options"]}, ensure_ascii=False)
    review = {**params, "instruction": {**ins, "user": ins["user"] + _REVIEW + shown}}
    try:
        return generate(review, left, env, sleep, post)
    except GenError:
        return draft

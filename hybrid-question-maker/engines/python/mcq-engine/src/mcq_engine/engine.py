"""MCQ engine: validate_mcqs. No AI providers, no MongoDB, no network. The orchestrator persists the result."""
from __future__ import annotations

import json

from .protocol import EngineError, EngineInfo, EngineResult
from .validate import validate_batch

NAME = "mcq-engine"
VERSION = "0.1.0"
MAX_QUESTIONS = 300


def _questions(req: dict) -> list:
    inp = req.get("input") or {}
    params = inp.get("params") or {}
    if "questions" in params:
        items = params["questions"]
    else:
        items = None
        for ref in inp.get("refs") or []:
            if ref.get("kind") == "inline" and isinstance(ref.get("data"), str):
                try:
                    doc = json.loads(ref["data"])
                except ValueError:
                    raise EngineError("invalid_request", "inline reference is not valid JSON")
                items = doc.get("questions") if isinstance(doc, dict) else doc
                break
        if items is None:
            raise EngineError("invalid_request", "Pass params.questions (a list) or an inline JSON reference")
    if not isinstance(items, list):
        raise EngineError("invalid_params", "questions must be a list")
    if len(items) > MAX_QUESTIONS:
        raise EngineError("input_too_large", f"At most {MAX_QUESTIONS} questions per call", details={"count": len(items)})
    return items


def validate_mcqs(req: dict):
    result = validate_batch(_questions(req))
    s = result["summary"]
    warnings = []
    if s["invalid"]:
        warnings.append(f"{s['invalid']} question(s) are invalid and need editing before use")
    if s["needs_review"]:
        warnings.append(f"{s['needs_review']} question(s) need teacher review")
    return EngineResult(result, warnings=warnings)


INFO = EngineInfo(NAME, VERSION, {"describe": lambda r: INFO.describe(), "ping": lambda r: {"pong": True}, "validate_mcqs": validate_mcqs}, [])

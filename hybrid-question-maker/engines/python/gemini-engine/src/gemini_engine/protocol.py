"""Protocol v2: JSON Lines over stdin/stdout. One request line in, exactly one response line out.

The engine NEVER speaks first and never works on its own: every action is the answer to a request line sent by the Go
orchestrator. It has no way to contact another engine.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Dict, Optional, TextIO

from . import LANGUAGE, NAME, VERSION
from .config import describe as describe_gemini
from . import generate as gen
from .manager import runtime

PROTOCOL = "2"
PHASE = 2
OPERATIONS = ("system.ping", "system.health", "system.describe", "system.shutdown", "question.generate")

_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_OP = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
_KEYS = {"protocol_version", "request_id", "task_id", "operation", "params", "deadline_ms"}
_STARTED = time.monotonic()


class EngineError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False, details: Optional[dict] = None):
        super().__init__(message)
        self.code, self.message, self.retryable, self.details = code, message, retryable, details or {}


def _response(rid: Optional[str], data: Optional[dict] = None, error: Optional[EngineError] = None) -> Dict[str, Any]:
    ok = error is None
    err = None if ok else {"code": error.code, "message": error.message, "retryable": error.retryable}
    if err is not None and getattr(error, "details", None):
        err["details"] = error.details
    return {
        "protocol_version": PROTOCOL,
        "request_id": rid,
        "engine": {"name": NAME, "version": VERSION, "language": LANGUAGE},
        "ok": ok,
        "status": "succeeded" if ok else "failed",
        "data": data if ok else None,
        "error": err,
    }


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def parse_request(line: str) -> tuple[Optional[str], dict]:
    """-> (request_id or None, request). Raises EngineError with the contract's error codes."""
    try:
        obj = json.loads(line)
    except ValueError:
        raise EngineError("invalid_json", "Request line is not valid JSON")
    if not isinstance(obj, dict):
        raise EngineError("invalid_request", "Request must be a JSON object")
    rid = obj.get("request_id")
    rid = rid if isinstance(rid, str) and _ID.match(rid) else None
    try:
        pv = obj.get("protocol_version")
        if not isinstance(pv, str):
            raise EngineError("invalid_request", "protocol_version is required")
        if pv != PROTOCOL:
            raise EngineError("unsupported_protocol", "Only protocol_version 2 is supported")
        extra = set(obj) - _KEYS
        if extra:
            raise EngineError("invalid_request", "Unknown field in request")
        for k in ("request_id", "task_id"):
            if not isinstance(obj.get(k), str) or not _ID.match(obj[k]):
                raise EngineError("invalid_request", f"{k} is missing or invalid")
        op = obj.get("operation")
        if not isinstance(op, str) or len(op) > 80 or not _OP.match(op):
            raise EngineError("invalid_request", "operation is missing or invalid")
        if "params" in obj and not isinstance(obj["params"], dict):
            raise EngineError("invalid_request", "params must be an object")
        if "deadline_ms" in obj and not (_is_int(obj["deadline_ms"]) and 1 <= obj["deadline_ms"] <= 600000):
            raise EngineError("invalid_request", "deadline_ms must be an integer between 1 and 600000")
    except EngineError as e:
        e.rid = rid  # type: ignore[attr-defined]
        raise
    return rid, obj


def _health() -> dict:
    rt = runtime()
    g = describe_gemini(rt.env)                       # the Gemini block older dashboards read (kept as it was)
    gs = rt.states["gemini"]
    g["api_requests_made"] = gs.requests
    g["key_slots"] = gs.pool.summary()                # counts only: never a key
    ai = rt.health_report()                           # every provider: configured / ready / rate-limited / auth failure / unavailable
    return {
        "state": "degraded" if ai["issues"] else "ready",  # a missing key is reported in details and as ai_not_configured, it must not fail readiness
        "uptime_ms": int((time.monotonic() - _STARTED) * 1000),
        "phase": PHASE,
        "details": {"gemini": g, "ai": ai, "network_client_loaded": True},
    }


def _describe() -> dict:
    return {"name": NAME, "version": VERSION, "language": LANGUAGE, "kind": "ai", "phase": PHASE, "operations": list(OPERATIONS),
            "notes": "Phase 2.1: question.generate writes ONE MCQ per request through any configured provider (Gemini, OpenAI, Groq) "
                     "with per-provider key rotation and configurable fallback; every answer passes the same strict validation."}


def _generate(req: dict) -> dict:
    try:
        return gen.generate_reviewed(req.get("params") or {}, req.get("deadline_ms"))
    except gen.GenError as e:
        raise EngineError(e.code, e.message, e.retryable, e.details)


HANDLERS: Dict[str, Callable[[dict], dict]] = {
    "question.generate": _generate,
    "system.ping": lambda req: {"pong": True},
    "system.health": lambda req: _health(),
    "system.describe": lambda req: _describe(),
    "system.shutdown": lambda req: {"stopping": True},
}


def handle_line(line: str) -> tuple[Dict[str, Any], bool]:
    """-> (response, keep_running)."""
    try:
        rid, req = parse_request(line)
    except EngineError as e:
        return _response(getattr(e, "rid", None), error=e), True
    op = req["operation"]
    handler = HANDLERS.get(op)
    if handler is None:
        return _response(rid, error=EngineError("unsupported_operation", "Operation is not supported by this engine")), True
    try:
        return _response(rid, data=handler(req)), op != "system.shutdown"
    except EngineError as e:
        return _response(rid, error=e), True
    except Exception:  # never let an exception kill the loop or leak details
        return _response(rid, error=EngineError("internal_error", "The engine failed while handling the request", True)), True


def serve(stdin: TextIO, stdout: TextIO) -> int:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        resp, keep = handle_line(line)
        stdout.write(json.dumps(resp, ensure_ascii=False, separators=(",", ":")) + "\n")
        stdout.flush()
        if not keep:
            break
    return 0

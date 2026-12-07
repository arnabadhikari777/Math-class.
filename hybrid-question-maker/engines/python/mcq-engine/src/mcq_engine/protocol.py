"""Engine stdin/stdout protocol (contract: shared/contracts/engine-*.schema.json).

Handlers may return plain data or an EngineResult, and may raise EngineError (additive, still protocol v1).
One JSON object per line on stdin -> exactly one JSON object per line on stdout.
Logs go to stderr only. Exit code 0 even for protocol-level failures; non-zero means a crash.
Standard library only. This shim is intentionally small and duplicated per engine; the
conformance suite in shared/conformance guards against drift.
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, Optional

PROTOCOL_VERSION = "1"
_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_OP = re.compile(r"^[a-z][a-z0-9_]{1,63}$")

Handler = Callable[[dict], object]


class EngineError(Exception):
    """Raise from a handler to return a clean, contract-shaped failure (never a crash)."""

    def __init__(self, code: str, message: str, retryable: bool = False, details: Optional[dict] = None):
        super().__init__(message)
        self.code, self.message, self.retryable, self.details = code, message, retryable, details


class EngineResult:
    """Handler return value when it also produces output_refs and/or warnings (additive, protocol v1)."""

    def __init__(self, data=None, output_refs: Optional[list] = None, warnings: Optional[list] = None):
        self.data, self.output_refs, self.warnings = data, output_refs or [], warnings or []


class EngineInfo:
    def __init__(self, name: str, version: str, operations: Dict[str, Handler], planned: Iterable[str]):
        self.name, self.version = name, version
        self.operations = operations
        self.planned = list(planned)

    def describe(self) -> dict:
        return {
            "name": self.name, "version": self.version, "protocol_version": PROTOCOL_VERSION,
            "operations": sorted(self.operations), "planned_operations": self.planned,
        }


def _response(info: EngineInfo, req: Optional[dict], started: float, started_at: str, *,
              data=None, error: Optional[dict] = None, output_refs=None, warnings=None) -> dict:
    req = req or {}
    out = {
        "protocol_version": PROTOCOL_VERSION,
        "request_id": req.get("request_id") if isinstance(req.get("request_id"), str) else None,
        "job_id": req.get("job_id") if isinstance(req.get("job_id"), str) else None,
        "engine": {"name": info.name, "version": info.version},
        "operation": req.get("operation") if isinstance(req.get("operation"), str) else None,
        "status": "failed" if error else "succeeded",
        "ok": error is None,
        "metadata": {"started_at": started_at, "duration_ms": round((time.perf_counter() - started) * 1000, 3), "warnings": list(warnings or [])},
    }
    if error:
        out["error"] = error
    else:
        out["data"] = data
        if output_refs:
            out["output_refs"] = output_refs
    return out


def _err(code: str, message: str, retryable: bool = False, details: Optional[dict] = None) -> dict:
    out = {"code": code, "message": message, "retryable": retryable}
    if details:
        out["details"] = details
    return out


def handle_line(info: EngineInfo, line: str) -> dict:
    started, started_at = time.perf_counter(), datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        req = json.loads(line)
    except ValueError:
        return _response(info, None, started, started_at, error=_err("invalid_json", "Request is not valid JSON"))
    if not isinstance(req, dict):
        return _response(info, None, started, started_at, error=_err("invalid_request", "Request must be a JSON object"))
    if req.get("protocol_version") != PROTOCOL_VERSION:
        return _response(info, req, started, started_at, error=_err("unsupported_protocol", "Only protocol_version \"1\" is supported"))
    for key, pattern in (("request_id", _ID), ("job_id", _ID), ("operation", _OP)):
        value = req.get(key)
        if not isinstance(value, str) or not pattern.match(value):
            return _response(info, req, started, started_at, error=_err("invalid_request", f"Missing or invalid field: {key}"))
    op = req["operation"]
    handler = info.operations.get(op)
    if handler is None:
        code = "not_implemented" if op in info.planned else "unknown_operation"
        return _response(info, req, started, started_at, error=_err(code, f"Operation '{op}' is not available in this engine version"))
    try:
        result = handler(req)
        if isinstance(result, EngineResult):
            return _response(info, req, started, started_at, data=result.data,
                             output_refs=result.output_refs, warnings=result.warnings)
        return _response(info, req, started, started_at, data=result)
    except EngineError as exc:
        return _response(info, req, started, started_at,
                         error=_err(exc.code, exc.message, exc.retryable, exc.details))
    except Exception as exc:  # engine bug: report, never crash the loop
        print(json.dumps({"level": "ERROR", "engine": info.name, "exception": exc.__class__.__name__}), file=sys.stderr)
        return _response(info, req, started, started_at, error=_err("internal_error", "Engine failed unexpectedly", retryable=True))


def serve(info: EngineInfo, stdin=None, stdout=None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        if not line.strip():
            continue
        stdout.write(json.dumps(handle_line(info, line), separators=(",", ":"), ensure_ascii=False) + "\n")
        stdout.flush()
    return 0

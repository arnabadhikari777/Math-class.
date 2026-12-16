import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gemini_engine import protocol  # noqa: E402
from gemini_engine.config import describe  # noqa: E402

REQ = {"protocol_version": "2", "request_id": "req-0000001", "task_id": "task-0000001", "operation": "system.ping"}


def call(obj_or_text):
    line = obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text)
    return protocol.handle_line(line)[0]


def test_ping_and_health():
    r = call(REQ)
    assert r["ok"] and r["data"] == {"pong": True} and r["request_id"] == "req-0000001"
    h = call({**REQ, "operation": "system.health"})
    assert h["data"]["phase"] == 2 and h["data"]["details"]["gemini"]["api_requests_made"] == 0


def test_invalid_json_and_shapes():
    assert call("{nope")["error"]["code"] == "invalid_json" and call("{nope")["request_id"] is None
    assert call("[1]")["error"]["code"] == "invalid_request"
    assert call({**REQ, "extra": 1})["error"]["code"] == "invalid_request"
    assert call({**REQ, "protocol_version": "1"})["error"]["code"] == "unsupported_protocol"
    assert call({**REQ, "params": []})["error"]["code"] == "invalid_request"
    assert call({**REQ, "deadline_ms": 0})["error"]["code"] == "invalid_request"
    assert call({**REQ, "deadline_ms": True})["error"]["code"] == "invalid_request"
    assert call({**REQ, "request_id": "x"})["request_id"] is None


def test_business_operations_are_not_supported():
    for op in ("gemini.generate_questions", "verify.answer", "system.reboot"):
        assert call({**REQ, "operation": op})["error"]["code"] == "unsupported_operation"


def test_shutdown_stops_loop():
    resp, keep = protocol.handle_line(json.dumps({**REQ, "operation": "system.shutdown"}))
    assert resp["ok"] and keep is False


def test_config_never_reveals_keys():
    env = {"GEMINI_API_KEY_1": "AIzaSECRETSECRETSECRETSECRET", "GEMINI_API_KEY_2": "k2", "AI_GEMINI_DEFAULT_MODEL": "gemini-test-model"}
    d = describe(env)
    assert d["key_count"] == 2 and d["configured"] is True
    assert "AIza" not in json.dumps(d) and "SECRET" not in json.dumps(d)
    assert describe({"AI_GEMINI_THINKING_LEVEL": "weird"})["issues"]
    assert describe({})["configured"] is False


def test_only_the_gemini_client_module_touches_the_network():
    files = {p.name: p.read_text() for p in (ROOT / "src").rglob("*.py")}
    for name, src in files.items():
        for banned in ("import requests", "import httpx", "import socket", "google.genai", "import aiohttp", "subprocess"):
            assert banned not in src, (name, banned)
        if name != "client.py":
            assert "urllib.request" not in src, name


def test_process_is_silent_until_instructed_and_exits_on_eof():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    p = subprocess.Popen([sys.executable, "-m", "gemini_engine"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
    p.stdin.write(json.dumps(REQ) + "\n")
    p.stdin.flush()
    assert json.loads(p.stdout.readline())["data"] == {"pong": True}
    p.stdin.close()
    assert p.wait(timeout=5) == 0
    assert p.stdout.read() == ""

import io
import json

from ai_engine.engine import INFO
from ai_engine.protocol import handle_line, serve

REQ = {"protocol_version": "1", "request_id": "req-0000001", "job_id": "job-0000001"}


def call(**over):
    return handle_line(INFO, json.dumps({**REQ, **over}))


def test_ping_and_describe():
    assert call(operation="ping")["data"] == {"pong": True}
    d = call(operation="describe")["data"]
    assert d["name"] == "ai-engine" and "generate_questions" in d["operations"] and d["planned_operations"] == []


def test_no_operation_is_still_planned():
    assert INFO.planned == []


def test_unknown_operation_and_bad_input():
    assert call(operation="nope_nope")["error"]["code"] == "unknown_operation"
    assert handle_line(INFO, "{bad")["error"]["code"] == "invalid_json"
    assert call(operation="ping", job_id="x")["error"]["code"] == "invalid_request"


def test_network_code_lives_only_in_provider_adapters():
    """Provider-specific/network code is isolated in providers/; question logic never touches the network."""
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[1] / "src" / "ai_engine"
    for p in src.rglob("*.py"):
        text = p.read_text()
        for banned in ("urllib.request", "import socket", "import requests", "import httpx", "import openai", "import anthropic"):
            if banned in text:
                assert p.parent.name == "providers", f"{banned} found outside providers/: {p}"


def test_serve_loop():
    out = io.StringIO()
    serve(INFO, io.StringIO(json.dumps({**REQ, "operation": "ping"}) + "\n"), out)
    assert json.loads(out.getvalue())["ok"] is True

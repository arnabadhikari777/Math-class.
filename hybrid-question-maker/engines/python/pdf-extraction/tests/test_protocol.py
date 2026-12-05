import io
import json

from pdf_extraction.engine import INFO
from pdf_extraction.protocol import handle_line, serve

REQ = {"protocol_version": "1", "request_id": "req-0000001", "job_id": "job-0000001"}


def call(**over):
    return handle_line(INFO, json.dumps({**REQ, **over}))


def test_ping_and_describe():
    assert call(operation="ping")["data"] == {"pong": True}
    d = call(operation="describe")["data"]
    assert d["name"] == "pdf-extraction" and "extract_text" in d["operations"]


def test_implemented_operations_are_listed_and_need_input():
    d = call(operation="describe")["data"]
    assert {"extract_text", "extract_pages", "extract_images"} <= set(d["operations"]) and d["planned_operations"] == []
    r = call(operation="extract_text")
    assert r["status"] == "failed" and r["error"]["retryable"] is False


def test_unknown_operation_and_bad_input():
    assert call(operation="nope_nope")["error"]["code"] == "unknown_operation"
    assert handle_line(INFO, "{bad")["error"]["code"] == "invalid_json"
    assert handle_line(INFO, "[1]")["error"]["code"] == "invalid_request"
    assert call(operation="ping", request_id="x")["error"]["code"] == "invalid_request"
    assert call(operation="ping", protocol_version="2")["error"]["code"] == "unsupported_protocol"


def test_serve_loop_one_response_per_line():
    out = io.StringIO()
    lines = json.dumps({**REQ, "operation": "ping"}) + "\n\n" + json.dumps({**REQ, "operation": "describe"}) + "\n"
    serve(INFO, io.StringIO(lines), out)
    assert len(out.getvalue().splitlines()) == 2

"""question.generate against a REAL local HTTP server that imitates the Gemini REST API.

These are genuine end-to-end tests of the engine's HTTP client, key fallback, retry and validation code. They do NOT call
Google (no network and no key is available in the test environment): the live Gemini service itself is not tested here.
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gemini_engine import generate as g  # noqa: E402
from gemini_engine import protocol  # noqa: E402

GOOD = {"question_text": "What is 12 x 7?", "options": {"A": "74", "B": "84", "C": "94", "D": "82"}, "correct_option": "B",
        "explanation": "12 x 7 = 84.", "check": {"kind": "value", "expression": "12*7"}}


def gemini_body(obj, finish="STOP"):
    text = obj if isinstance(obj, str) else json.dumps(obj)
    return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}]}


class Fake:
    """Scripted server: each request pops the next (status, body) for the key it carries, or uses the default script."""

    def __init__(self):
        self.script = {}   # key -> list of (status, body)
        self.default = []
        self.seen = []     # (key, path, payload)
        self.srv = HTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def _handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(n) or b"{}")
                key = self.headers.get("x-goog-api-key")
                fake.seen.append((key, self.path, payload))
                q = fake.script.get(key) or fake.default
                status, body = q.pop(0) if q else (200, gemini_body(GOOD))
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        return H

    def close(self):
        self.srv.shutdown()


@pytest.fixture()
def fake():
    f = Fake()
    yield f
    f.close()


def params(difficulty=3):
    return {"contract": "question-generate/1", "instruction": {"system": "S" * 30, "user": "U" * 30},
            "context": {"class_name": "Class 5", "subject": "Mathematics", "chapter": "Multiplication", "difficulty": difficulty}}


def env(fake, **extra):
    e = {"HYBRID_ENV": "testing", "AI_GEMINI_BASE_URL": fake.url, "AI_GEMINI_DEFAULT_MODEL": "gemini-test", "AI_GEMINI_STRUCTURED": "1", **extra}
    g.pool(e, fresh=True)
    return e


def run(fake, e, **kw):
    return g.generate(params(), 60000, e, sleep=lambda s: None, **kw)


def err(fn):
    with pytest.raises(g.GenError) as ei:
        fn()
    return ei.value


def test_success_returns_one_validated_question_and_sends_structured_request(fake):
    e = env(fake, GEMINI_API_KEY_1="key-one")
    out = run(fake, e)
    assert out["question"]["options"]["B"] == "84" and out["question"]["correct_option"] == "B"
    assert out["provider"] == "gemini" and out["model"] == "gemini-test" and out["attempts"] == 1
    # the normalised contract also carries the selection the question was written for and generation metadata
    assert out["context"] == {"class_name": "Class 5", "subject": "Mathematics", "chapter": "Multiplication", "difficulty": 3}
    assert out["fallback"]["used"] is False and out["generated_at"].endswith("Z")
    key, path, payload = fake.seen[0]
    assert key == "key-one" and path == "/models/gemini-test:generateContent"
    cfg = payload["generationConfig"]
    # Phase 2.1: the schema travels as responseJsonSchema (current Gemini API); the legacy responseSchema is only a fallback rung
    assert cfg["responseMimeType"] == "application/json" and cfg["responseJsonSchema"]["required"][0] == "question_text"
    assert "responseSchema" not in cfg
    assert payload["systemInstruction"]["parts"][0]["text"] == "S" * 30
    assert "key-one" not in json.dumps(out)   # the key is never part of the result


def test_rate_limited_key_falls_back_to_the_next_key(fake):
    e = env(fake, GEMINI_API_KEY_1="k1", GEMINI_API_KEY_2="k2")
    fake.script["k1"] = [(429, {"error": {"message": "Resource has been exhausted (e.g. check quota)."}})]
    out = run(fake, e)
    assert out["key_slot"] == 2 and [k for k, _, _ in fake.seen] == ["k1", "k2"]
    run(fake, e)  # k1 is parked now: the working key is used directly
    assert [k for k, _, _ in fake.seen][-1] == "k2"


def test_every_key_at_quota_reports_quota_exhausted_with_retry_hint(fake):
    e = env(fake, GEMINI_API_KEY_1="k1", GEMINI_API_KEY_2="k2")
    fake.default = [(429, {"error": {"message": "quota"}})] * 5
    x = err(lambda: run(fake, e))
    assert x.code == "quota_exhausted" and x.retryable is False and x.details["retry_after_s"] > 0


def test_rejected_key_is_disabled_and_the_next_one_used(fake):
    e = env(fake, GEMINI_API_KEY_1="bad", GEMINI_API_KEY_2="good")
    fake.script["bad"] = [(400, {"error": {"message": "API key not valid. Please pass a valid API key."}})]
    assert run(fake, e)["key_slot"] == 2
    assert g.pool().summary()["disabled"] == 1


def test_all_keys_rejected_is_not_configured(fake):
    e = env(fake, GEMINI_API_KEY_1="bad")
    fake.default = [(403, {"error": {"message": "forbidden"}})] * 3
    assert err(lambda: run(fake, e)).code == "ai_not_configured"


def test_temporary_server_errors_are_retried(fake):
    e = env(fake, GEMINI_API_KEY_1="k1")
    fake.default = [(503, {"error": {"message": "overloaded"}}), (500, {"error": {"message": "oops"}})]
    out = run(fake, e)
    assert out["attempts"] == 3 and out["question"]["question_text"].startswith("What is")


def test_persistent_server_errors_give_a_retryable_ai_unavailable(fake):
    e = env(fake, GEMINI_API_KEY_1="k1")
    fake.default = [(503, {"error": {"message": "down"}})] * 20
    x = err(lambda: run(fake, e))
    assert x.code == "ai_unavailable" and x.retryable is True


def test_network_failure_is_ai_unavailable():
    e = {"HYBRID_ENV": "testing", "AI_GEMINI_BASE_URL": "http://127.0.0.1:1", "GEMINI_API_KEY_1": "k"}
    g.pool(e, fresh=True)
    assert err(lambda: g.generate(params(), 20000, e, sleep=lambda s: None)).code == "ai_unavailable"


def test_malformed_output_is_retried_then_reported(fake):
    e = env(fake, GEMINI_API_KEY_1="k1")
    fake.default = [(200, gemini_body("this is not json")), (200, gemini_body({"question_text": "x"}))]
    assert run(fake, e)["attempts"] == 3  # two bad answers, then the default (valid) one
    fake.default = [(200, gemini_body("nope"))] * 5
    x = err(lambda: run(fake, e))
    assert x.code == "ai_bad_output" and x.retryable is True


@pytest.mark.parametrize("bad", [
    {**GOOD, "options": {"A": "1", "B": "1", "C": "2", "D": "3"}},                  # duplicate options
    {**GOOD, "options": {"A": "1", "B": "2", "C": "3"}},                              # three options
    {**GOOD, "options": {"A": "1", "B": "2", "C": "3", "D": "All of the above"}},     # banned option
    {**GOOD, "correct_option": "E"},
    {**GOOD, "correct_option": ["A", "B"]},                                           # two answers
    {**GOOD, "check": {"kind": "magic", "expression": "1"}},
    {**GOOD, "extra_field": 1},
    {**GOOD, "question_text": "short"},
])
def test_invalid_questions_are_rejected(bad):
    with pytest.raises(ValueError):
        g.validate_question(bad)


def test_fenced_json_is_tolerated_and_numbers_become_text():
    q = g.parse_model_text("```json\n" + json.dumps({**GOOD, "options": {"A": 74, "B": 84, "C": 94, "D": 82}}) + "\n```")
    assert q["options"]["A"] == "74"


def test_safety_block_is_a_non_retryable_rejection(fake):
    e = env(fake, GEMINI_API_KEY_1="k1")
    fake.default = [(200, {"promptFeedback": {"blockReason": "SAFETY"}})]
    x = err(lambda: run(fake, e))
    assert x.code == "ai_request_rejected" and x.retryable is False


def test_unknown_model_is_rejected_without_retries(fake):
    e = env(fake, GEMINI_API_KEY_1="k1")
    fake.default = [(404, {"error": {"message": "model not found"}})]
    assert err(lambda: run(fake, e)).code == "ai_request_rejected" and len(fake.seen) == 1


def test_models_without_thinking_support_are_retried_without_it(fake):
    e = env(fake, GEMINI_API_KEY_1="k1", AI_GEMINI_THINKING_LEVEL="minimal")
    fake.default = [(400, {"error": {"message": "Thinking level is not supported for this model"}})]
    out = run(fake, e)
    assert "thinkingConfig" in fake.seen[0][2]["generationConfig"] and "thinkingConfig" not in fake.seen[1][2]["generationConfig"]
    assert out["question"]["correct_option"] == "B"


def test_no_key_configured():
    e = {}
    g.pool(e, fresh=True)
    assert err(lambda: g.generate(params(), 5000, e)).code == "ai_not_configured"


def test_bad_params_and_unsafe_base_url(fake):
    assert err(lambda: g.generate({"contract": "nope"}, 5000, {"GEMINI_API_KEY": "k"})).code == "invalid_request"
    from gemini_engine.client import base_url, DEFAULT_BASE
    assert base_url({"AI_GEMINI_BASE_URL": "https://evil.example/v1"}) == DEFAULT_BASE   # a key can never be sent to another host
    assert base_url({"HYBRID_ENV": "testing", "AI_GEMINI_BASE_URL": "http://127.0.0.1:9"}) == "http://127.0.0.1:9"
    assert base_url({"AI_GEMINI_BASE_URL": "http://127.0.0.1:9"}) == DEFAULT_BASE        # production (the default) ignores any override


def test_protocol_level_error_codes_and_details(fake, monkeypatch):
    e = env(fake, GEMINI_API_KEY_1="k1")
    for k, v in e.items():
        monkeypatch.setenv(k, v)
    fake.default = [(429, {"error": {"message": "quota"}})] * 3
    line = json.dumps({"protocol_version": "2", "request_id": "req-0000001", "task_id": "task-0000001", "operation": "question.generate", "params": params(), "deadline_ms": 30000})
    resp, keep = protocol.handle_line(line)
    assert keep and resp["ok"] is False and resp["error"]["code"] == "quota_exhausted"
    assert resp["error"]["retryable"] is False and "retry_after_s" in resp["error"]["details"]
    assert "k1" not in json.dumps(resp)


def test_health_reports_slots_but_never_keys(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY_1", "AIzaSECRETVALUE")
    g.pool(None, fresh=True)
    h = protocol.handle_line(json.dumps({"protocol_version": "2", "request_id": "req-0000002", "task_id": "task-0000002", "operation": "system.health"}))[0]
    d = h["data"]["details"]["gemini"]
    assert d["key_slots"]["slots"] == 1 and "AIza" not in json.dumps(h)

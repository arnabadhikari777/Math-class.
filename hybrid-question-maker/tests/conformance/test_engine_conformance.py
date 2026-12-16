"""Every engine (Python, Rust, C++, Java) must behave identically on the Go <-> engine wire protocol (v2).

Each engine is started exactly as the Go Engine Manager starts it (command from its engine.json, same working directory),
driven directly over stdin/stdout with the same battery of messages, and every reply is validated against the shared JSON
Schemas with the standard `jsonschema` library - an independent implementation from the validator used inside Go.

Run: pytest tests/conformance   (build the engines first: deployment/build-engines.sh)
"""
import json
import os
import select
import subprocess
import time
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "shared" / "contracts" / "schemas"
ENGINES = sorted(ROOT.glob("engines/*/*/engine.json"))

_registry = Registry()
for _f in SCHEMAS.glob("*.schema.json"):
    _doc = json.loads(_f.read_text())
    _registry = _registry.with_resource(_f.name, Resource.from_contents(_doc))


def validator(name):
    return Draft202012Validator(json.loads((SCHEMAS / name).read_text()), registry=_registry)


RESPONSE = validator("engine-response.schema.json")
REQUEST = validator("engine-request.schema.json")
HEALTH = validator("health.schema.json")

GOOD = {"protocol_version": "2", "request_id": "req-0000001", "task_id": "task-0000001", "operation": "system.ping"}


# (name, raw line sent, expected error code or None, expected request_id echoed)
CASES = [
    ("ping", json.dumps(GOOD), None, "req-0000001"),
    ("ping with params and deadline", json.dumps({**GOOD, "params": {"a": 1}, "deadline_ms": 5000}), None, "req-0000001"),
    ("invalid json", "{this is not json", "invalid_json", None),
    ("truncated json", '{"protocol_version":"2"', "invalid_json", None),
    ("json array", "[1,2,3]", "invalid_request", None),
    ("json string", '"hello"', "invalid_request", None),
    ("unknown field", json.dumps({**GOOD, "extra": 1}), "invalid_request", "req-0000001"),
    ("protocol 1", json.dumps({**GOOD, "protocol_version": "1"}), "unsupported_protocol", "req-0000001"),
    ("protocol missing", json.dumps({k: v for k, v in GOOD.items() if k != "protocol_version"}), "invalid_request", "req-0000001"),
    ("task_id missing", json.dumps({k: v for k, v in GOOD.items() if k != "task_id"}), "invalid_request", "req-0000001"),
    ("request_id too short", json.dumps({**GOOD, "request_id": "r1"}), "invalid_request", None),
    ("operation not lowercase", json.dumps({**GOOD, "operation": "System.Ping"}), "invalid_request", "req-0000001"),
    ("operation without dot", json.dumps({**GOOD, "operation": "ping"}), "invalid_request", "req-0000001"),
    ("params is an array", json.dumps({**GOOD, "params": []}), "invalid_request", "req-0000001"),
    ("deadline zero", json.dumps({**GOOD, "deadline_ms": 0}), "invalid_request", "req-0000001"),
    ("deadline boolean", json.dumps({**GOOD, "deadline_ms": True}), "invalid_request", "req-0000001"),
    ("deadline string", json.dumps({**GOOD, "deadline_ms": "5"}), "invalid_request", "req-0000001"),
    ("business op: generate questions", json.dumps({**GOOD, "operation": "gemini.generate_questions"}), "unsupported_operation", "req-0000001"),
    ("business op: verify answer", json.dumps({**GOOD, "operation": "verify.answer"}), "unsupported_operation", "req-0000001"),
    ("business op: export", json.dumps({**GOOD, "operation": "export.questions"}), "unsupported_operation", "req-0000001"),
    ("engine-to-engine call is impossible", json.dumps({**GOOD, "operation": "engine.call", "params": {"target": "other"}}), "unsupported_operation", "req-0000001"),
]


def start(manifest_path):
    m = json.loads(manifest_path.read_text())
    cwd = manifest_path.parent
    cmd = list(m["command"])
    if "/" in cmd[0] and not os.path.isabs(cmd[0]):
        cmd[0] = str(cwd / cmd[0])
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    env.update(m.get("env", {}))
    for k in m.get("env_passthrough", []):
        if k in os.environ:
            env[k] = os.environ[k]
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    return m, p


def exchange(p, raw, timeout=10):
    p.stdin.write(raw + "\n")
    p.stdin.flush()
    ready, _, _ = select.select([p.stdout], [], [], timeout)
    assert ready, "engine did not answer"
    return p.stdout.readline()


@pytest.fixture(params=ENGINES, ids=lambda p: p.parent.name + "/" + json.loads(p.read_text())["language"])
def engine(request):
    m, p = start(request.param)
    time.sleep(0.4)  # let a JVM/interpreter settle; the engine must STILL be silent
    yield m, p
    if p.poll() is None:
        p.kill()
    p.wait(timeout=5)


def test_four_engines_exist():
    assert {json.loads(e.read_text())["language"] for e in ENGINES} == {"python", "rust", "cpp", "java"}, "exactly these four engines (no C engine)"


def test_manifests_use_protocol_2_and_only_the_declared_operations(engine):
    m, _ = engine
    assert m["protocol_version"] == "2"
    business = {"gemini-engine": {"question.generate"}, "answer-verification-rust": {"answer.verify"}, "answer-verification-cpp": {"answer.verify"}}.get(m["name"], set())
    assert set(m["operations"]) == {"system.ping", "system.health", "system.describe", "system.shutdown"} | business


def test_engine_is_silent_until_instructed(engine):
    _, p = engine
    ready, _, _ = select.select([p.stdout], [], [], 0.3)
    assert not ready, "an engine must not write anything before Go sends a request"
    assert p.poll() is None


@pytest.mark.parametrize("name,raw,code,rid", CASES, ids=[c[0] for c in CASES])
def test_battery(engine, name, raw, code, rid):
    m, p = engine
    out = exchange(p, raw)
    reply = json.loads(out)
    errors = sorted(RESPONSE.iter_errors(reply), key=lambda e: list(e.path))
    assert not errors, f"reply violates the schema: {[e.message for e in errors]}\n{out}"
    assert reply["engine"]["name"] == m["name"] and reply["engine"]["language"] == m["language"] and reply["engine"]["version"] == m["version"]
    assert reply["request_id"] == rid
    if code is None:
        assert reply["ok"] is True and reply["error"] is None
    else:
        assert reply["ok"] is False and reply["data"] is None and reply["error"]["code"] == code
    assert p.poll() is None, "bad input must never kill an engine"


def test_health_and_describe_contracts(engine):
    m, p = engine
    h = json.loads(exchange(p, json.dumps({**GOOD, "operation": "system.health", "request_id": "req-health01"})))
    assert not list(RESPONSE.iter_errors(h)) and not list(HEALTH.iter_errors(h["data"])), h
    assert h["data"]["state"] == "ready" and h["data"]["phase"] in (1, 2)
    d = json.loads(exchange(p, json.dumps({**GOOD, "operation": "system.describe", "request_id": "req-describ1"})))
    assert d["data"]["name"] == m["name"] and sorted(d["data"]["operations"]) == sorted(m["operations"])


def test_one_response_line_per_request_in_order(engine):
    _, p = engine
    for i in range(25):
        rid = f"req-seq{i:05d}"
        assert json.loads(exchange(p, json.dumps({**GOOD, "request_id": rid})))["request_id"] == rid


def test_unicode_and_large_params_are_handled(engine):
    _, p = engine
    big = {"text": "বাংলা ✓ " * 2000}
    r = json.loads(exchange(p, json.dumps({**GOOD, "params": big}, ensure_ascii=False)))
    assert r["ok"] is True


def test_shutdown_answers_then_exits(engine):
    _, p = engine
    r = json.loads(exchange(p, json.dumps({**GOOD, "operation": "system.shutdown", "request_id": "req-shutdown"})))
    assert r["ok"] and r["data"] == {"stopping": True}
    assert p.wait(timeout=10) == 0


def test_closing_stdin_stops_the_engine(engine):
    _, p = engine
    p.stdin.close()
    assert p.wait(timeout=10) == 0


def test_requests_in_the_examples_folder_are_valid():
    for f in (ROOT / "shared" / "contracts" / "requests").glob("*.json"):
        assert not list(REQUEST.iter_errors(json.loads(f.read_text()))), f.name

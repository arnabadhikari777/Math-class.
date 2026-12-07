"""Contract + conformance suite (needs: pip install -r ../../backend/requirements-dev.txt).

* every schema is a valid JSON Schema and the bundled examples validate (and bad ones do not);
* every engine found through its engine.json answers the protocol per the schemas, and its
  `describe` output matches its manifest (guards against drift between shim copies and manifests);
* C++ engines are exercised only if built; the Go orchestrator CLI only if a binary path is given in
  HQM_ORCHESTRATOR_BIN.
"""
import json
import os
import subprocess
from pathlib import Path

import jsonschema
import pytest
from referencing import Registry, Resource

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE.parent / "contracts"
ENGINES = HERE.parent.parent / "engines"


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


SCHEMAS = {p.name: load(p) for p in CONTRACTS.glob("*.schema.json")}
REGISTRY = Registry().with_resources(
    [(s["$id"], Resource.from_contents(s)) for s in SCHEMAS.values() if "$id" in s])


def validator(name):
    return jsonschema.Draft202012Validator(SCHEMAS[name], registry=REGISTRY)


def manifests():
    return sorted(ENGINES.rglob("engine.json"))


def test_all_schemas_are_valid_schemas():
    assert len(SCHEMAS) == 7
    for name, schema in SCHEMAS.items():
        jsonschema.Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("example,schema", [
    ("engine-request.valid.json", "engine-request.schema.json"),
    ("engine-response.succeeded.json", "engine-response.schema.json"),
    ("engine-response.failed.json", "engine-response.schema.json"),
    ("job.valid.json", "job.schema.json"),
    ("engine-manifest.valid.json", "engine-manifest.schema.json"),
    ("job.pipeline.valid.json", "job.schema.json"),
    ("structured-content.valid.json", "structured-content.schema.json"),
])
def test_examples_validate(example, schema):
    validator(schema).validate(load(CONTRACTS / "examples" / example))


def test_schemas_reject_bad_documents():
    req, resp = validator("engine-request.schema.json"), validator("engine-response.schema.json")
    good_req = load(CONTRACTS / "examples/engine-request.valid.json")
    for mutate in (
        lambda d: d.pop("job_id"), lambda d: d.update(operation="Bad Op"), lambda d: d.update(protocol_version="2"),
        lambda d: d.update(request_id="short"), lambda d: d.update(extra=1),
        lambda d: d["input"]["refs"][0].pop("path"),            # kind=file requires path
    ):
        doc = json.loads(json.dumps(good_req)); mutate(doc)
        assert not req.is_valid(doc), doc
    ok = load(CONTRACTS / "examples/engine-response.succeeded.json")
    failed = load(CONTRACTS / "examples/engine-response.failed.json")
    for doc in (
        {**ok, "ok": False}, {**ok, "status": "pending"}, {**ok, "error": failed["error"]},
        {k: v for k, v in failed.items() if k != "error"}, {**failed, "ok": True},
    ):
        assert not resp.is_valid(doc), doc


def test_manifest_schema_rejects_bad_manifest():
    v = validator("engine-manifest.schema.json")
    good = load(CONTRACTS / "examples/engine-manifest.valid.json")
    for bad in ({**good, "operations": []}, {**good, "language": "cobol"}, {**good, "name": "Bad Name"}):
        assert not v.is_valid(bad)


def test_every_manifest_is_valid_and_engines_are_the_approved_five():
    v = validator("engine-manifest.schema.json")
    found = {}
    for path in manifests():
        m = load(path)
        v.validate(m)
        found[m["name"]] = m["language"]
    assert found == {"pdf-extraction": "python", "ai-engine": "python", "ocr-engine": "cpp", "image-processing": "cpp", "mcq-engine": "python"}


def run_engine(manifest_path, lines):
    m = load(manifest_path)
    cwd = manifest_path.parent
    cmd = list(m["command"])
    if "/" in cmd[0]:
        cmd[0] = str(cwd / cmd[0])
        if not os.path.exists(cmd[0]):
            pytest.skip(f"not built: {m['command'][0]}")
    env = {"PATH": os.environ["PATH"], **m.get("env", {})}
    proc = subprocess.run(cmd, cwd=cwd, env=env, input="\n".join(lines) + "\n", capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout.splitlines()
    assert len(out) == len(lines), "exactly one response line per request line"
    return m, [json.loads(l) for l in out]


IDS = {"protocol_version": "1", "request_id": "req-0000001", "job_id": "job-0000001"}


@pytest.mark.parametrize("manifest_path", manifests(), ids=lambda p: p.parent.name)
def test_engine_speaks_the_protocol(manifest_path):
    resp_v = validator("engine-response.schema.json")
    req = lambda **kw: json.dumps({**IDS, **kw})
    m, out = run_engine(manifest_path, [
        req(operation="ping"), req(operation="describe"), req(operation="definitely_unknown"),
        "{not json", req(operation="ping", request_id="x"),
    ] + [req(operation=op) for op in OPS_UNDER_TEST(manifest_path)])
    for r in out:
        resp_v.validate(r)
        assert r["engine"] == {"name": m["name"], "version": m["version"]}
    ping, describe, unknown, badjson, badreq, *op_results = out
    assert ping["ok"] and ping["data"] == {"pong": True} and ping["request_id"] == IDS["request_id"]
    assert describe["data"] == {"name": m["name"], "version": m["version"], "protocol_version": "1",
                                "operations": sorted(m["operations"]), "planned_operations": m["planned_operations"]}
    assert unknown["error"]["code"] == "unknown_operation" and unknown["error"]["retryable"] is False
    for op, r in zip(OPS_UNDER_TEST(manifest_path), op_results):  # every implemented op fails cleanly (or succeeds) without input
        assert r["operation"] == op
        if not r["ok"]:
            assert r["error"]["code"] not in ("internal_error", "not_implemented", "unknown_operation"), (op, r["error"])
            assert r["error"]["retryable"] is False, (op, r["error"])
    assert badjson["error"]["code"] == "invalid_json" and badjson["request_id"] is None
    assert badreq["error"]["code"] == "invalid_request"


def OPS_UNDER_TEST(manifest_path):
    return [o for o in load(manifest_path)["operations"] if o not in ("ping", "describe")]


def test_go_orchestrator_cli_if_built():
    binary = os.environ.get("HQM_ORCHESTRATOR_BIN")
    if not binary or not Path(binary).exists():
        pytest.skip("set HQM_ORCHESTRATOR_BIN to a built orchestrator binary")
    proc = subprocess.run([binary, "-engines", str(ENGINES), "ping", "pdf-extraction"], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    resp = json.loads(proc.stdout)
    validator("engine-response.schema.json").validate(resp)
    assert resp["data"] == {"pong": True}


def test_mcq_engine_output_matches_the_mcq_schema():
    """Every standardised MCQ the mcq-engine produces - valid, doubtful or broken - must satisfy contracts/mcq-question.schema.json."""
    v = validator("mcq-question.schema.json")
    example = load(CONTRACTS / "examples/mcq-question.valid.json")
    v.validate(example)
    path = ENGINES / "python/mcq-engine/engine.json"
    questions = [
        {"question_text": "2 + 2 = ?", "options": ["3", "4", "5", "6"], "correct_option": "B", "source_page": 1},
        {"question_text": "Find the angle in the figure", "options": ["1", "2", "3"], "requires_image": True},
        {"question_text": "", "options": None, "correct_option": "Z"},
        "not an object",
        {"question_text": "2 + 2 = ?", "options": ["3", "4", "5", "6"], "correct_option": "B"},
    ]
    req = json.dumps({**IDS, "operation": "validate_mcqs", "input": {"params": {"questions": questions}}})
    _m, (resp,) = run_engine(path, [req])
    assert resp["ok"], resp
    out = resp["data"]["questions"]
    assert len(out) == len(questions) and resp["data"]["summary"]["total"] == 5
    for q in out:
        if "content_key" in q:
            v.validate(q)
    assert out[1]["image_requirement_note"] == "Image Required" and out[1]["validation_status"] == "invalid"
    assert out[4]["validation_status"] == "needs_review" and out[4]["duplicate_of_index"] == 0

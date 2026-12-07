"""API parity: the Go orchestrator must answer the documented endpoints exactly like the Flask compatibility backend.

Runs the REAL Go binary (HQM_ORCHESTRATOR_BIN, built with `go build ./cmd/orchestrator`) beside the Flask app (in-process,
Mongo double). Compares status codes, envelopes, error codes and headers, and validates Go responses against the schemas.
Skipped when no binary is given. Flask stays in place until this passes (Phase 2 rule).
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import jsonschema
import pytest

from test_contracts_and_engines import ENGINES, validator

BIN = os.environ.get("HQM_ORCHESTRATOR_BIN")
SECRET, INTERNAL = "s" * 40, "i" * 40
ORIGIN = "http://localhost:3000"
KEY = "parity-test-key-0123456789abcdef"

pytestmark = pytest.mark.skipif(not BIN or not Path(BIN).exists(), reason="set HQM_ORCHESTRATOR_BIN to a built orchestrator binary")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def go_server(tmp_path_factory):
    port = free_port()
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path_factory.mktemp("home")), "PORT": str(port), "HYBRID_BIND": "127.0.0.1",
           "HYBRID_ENV": "testing", "HYBRID_SECRET_KEY": SECRET, "INTERNAL_API_SECRET": INTERNAL, "HYBRID_STORE": "memory",
           "HYBRID_API_KEYS": f"parity:admin:{KEY}", "HYBRID_ALLOWED_ORIGINS": ORIGIN, "HYBRID_ENGINES_DIR": str(ENGINES),
           "HYBRID_WORK_DIR": str(tmp_path_factory.mktemp("work")), "HYBRID_LOG_LEVEL": "WARN"}
    proc = subprocess.Popen([BIN, "serve"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/v1/health", timeout=1).read()
            break
        except Exception:
            if proc.poll() is not None:
                pytest.fail("orchestrator exited: " + proc.stdout.read())
            time.sleep(0.1)
    yield base
    proc.terminate()
    proc.wait(timeout=15)


@pytest.fixture(scope="module")
def flask_client():
    backend = Path(__file__).resolve().parents[2] / "backend"
    sys.path.insert(0, str(backend))
    import mongomock
    from hqm import create_app
    from hqm.config import Settings
    from hqm.database import MongoService
    from hqm.services import build_services
    st = Settings.from_env({"HYBRID_ENV": "testing", "HYBRID_SECRET_KEY": SECRET, "INTERNAL_API_SECRET": INTERNAL,
                            "HYBRID_MONGODB_URI": "mongodb://u:p@db.example.invalid:27017/", "HYBRID_DATABASE_NAME": "hybrid_test",
                            "HYBRID_API_BASE_URL": "http://localhost:5001", "HYBRID_ALLOWED_ORIGINS": ORIGIN})
    mongo = MongoService(st.mongodb_uri, st.database_name, client_factory=lambda uri, **kw: mongomock.MongoClient())
    return create_app(st, build_services(st, mongo)).test_client()


def go(base, method, path, headers=None):
    req = urllib.request.Request(base + path, method=method, headers=headers or {}, data=b"" if method == "POST" else None)
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        r = e
    body = r.read()
    return r.status if hasattr(r, "status") else r.code, dict(r.headers), (json.loads(body) if body else None)


def fl(client, method, path, headers=None):
    r = client.open(path, method=method, headers=headers or {})
    return r.status_code, dict(r.headers), (r.get_json() if r.data else None)


CASES = [
    ("GET", "/api/v1/health", None),
    ("GET", "/api/v1/health/ready", None),
    ("GET", "/api/v1/internal/ping", None),
    ("GET", "/api/v1/internal/ping", {"X-Internal-Secret": "wrong"}),
    ("GET", "/api/v1/internal/ping", {"X-Internal-Secret": INTERNAL}),
    ("GET", "/api/v1/does-not-exist", None),
    ("GET", "/", None),
    ("POST", "/api/v1/health", None),
    ("GET", "/api/v1/health", {"Origin": ORIGIN}),
    ("GET", "/api/v1/health", {"Origin": "https://evil.example"}),
    ("OPTIONS", "/api/v1/health", {"Origin": ORIGIN, "Access-Control-Request-Method": "GET"}),
]


@pytest.mark.parametrize("method,path,headers", CASES, ids=[f"{m} {p} {sorted((h or {}).keys())}" for m, p, h in CASES])
def test_go_matches_flask(go_server, flask_client, method, path, headers):
    gs, gh, gb = go(go_server, method, path, headers)
    fs, fh, fb = fl(flask_client, method, path, headers)
    assert gs == fs, (gs, gb, fs, fb)
    if fb is not None:
        assert gb is not None and gb["ok"] == fb["ok"]
        validator("envelope.schema.json").validate(gb)
        if not fb["ok"]:
            assert gb["error"]["code"] == fb["error"]["code"]
        elif path.endswith("/health"):
            assert set(fb["data"]) <= set(gb["data"]) and gb["data"]["status"] == fb["data"]["status"] and gb["data"]["service"] == fb["data"]["service"]
        elif path.endswith("/ready"):
            assert gb["data"]["status"] == fb["data"]["status"] == "ready" and "database" in gb["data"]["checks"] and "database" in fb["data"]["checks"]
    glow = {k.lower(): v for k, v in gh.items()}
    flow = {k.lower(): v for k, v in fh.items()}
    for h in ("x-api-version", "x-content-type-options", "cache-control", "x-request-id", "access-control-allow-origin", "vary"):
        assert (h in glow) == (h in flow), (h, glow, flow)
    for h in ("x-api-version", "x-content-type-options", "access-control-allow-origin"):
        if h in flow:
            assert glow[h] == flow[h]
    if method == "OPTIONS" and gs == 204:
        assert "authorization" in glow["access-control-allow-headers"].lower()


def test_go_responses_validate_against_job_and_error_schemas(go_server):
    h = {"Authorization": f"Bearer {KEY}"}
    status, _, body = go(go_server, "GET", "/api/v1/engines?check=true", h)
    assert status == 200 and {e["name"] for e in body["data"]["engines"]} == {"pdf-extraction", "ai-engine", "ocr-engine", "image-processing", "mcq-engine"}
    assert all(e["status"] == "ok" for e in body["data"]["engines"]), body
    req = urllib.request.Request(go_server + "/api/v1/jobs", method="POST", headers={**h, "Content-Type": "application/json"},
                                 data=json.dumps({"engine": "ai-engine", "operation": "list_models"}).encode())
    r = urllib.request.urlopen(req, timeout=30)
    job = json.loads(r.read())["data"]
    assert r.status == 202
    for _ in range(100):
        _, _, cur = go(go_server, "GET", "/api/v1/jobs/" + job["job_id"], h)
        if cur["data"]["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.1)
    assert cur["data"]["status"] == "succeeded"
    validator("job.schema.json").validate(cur["data"])
    assert any(p["provider"] == "local" for p in cur["data"]["result"]["providers"])

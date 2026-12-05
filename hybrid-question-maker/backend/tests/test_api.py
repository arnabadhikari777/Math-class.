import json
from pathlib import Path

import jsonschema

from conftest import SECRET, INTERNAL, URI

SCHEMA = json.loads((Path(__file__).resolve().parents[2] / "shared/contracts/envelope.schema.json").read_text())


def valid(resp):
    jsonschema.validate(resp.get_json(), SCHEMA)
    return resp.get_json()


def test_liveness(client):
    r = client.get("/api/v1/health")
    body = valid(r)
    assert r.status_code == 200 and body["data"]["status"] == "ok"
    assert r.headers["X-API-Version"] == "v1" and r.headers["X-Request-ID"]


def test_readiness_ok_and_database_initialised(client, mongo):
    r = client.get("/api/v1/health/ready")
    body = valid(r)
    assert r.status_code == 200 and body["data"]["status"] == "ready"
    assert mongo.db["hqm_meta"].find_one({"_id": "schema"})["schema_version"] == 1


def test_readiness_503_when_mongo_down(settings):
    from hqm import create_app
    from hqm.database import MongoService, MongoStatus
    from hqm.services import build_services

    class Down(MongoService):
        def client(self): return object()
        def ping(self): return MongoStatus(False, "unreachable")

    app = create_app(settings, build_services(settings, Down(settings.mongodb_uri, settings.database_name)))
    c = app.test_client()
    assert c.get("/api/v1/health").status_code == 200       # liveness unaffected
    r = c.get("/api/v1/health/ready")
    body = valid(r)
    assert r.status_code == 503 and body["ok"] is False
    assert body["data"]["checks"]["database"]["code"] == "unreachable"


def test_no_homepage_and_json_404_405(client):
    r = client.get("/")
    assert r.status_code == 404 and valid(r)["error"]["code"] == "not_found"
    assert valid(client.get("/api/v1/nope")).get("ok") is False
    r = client.post("/api/v1/health")
    assert r.status_code == 405 and valid(r)["error"]["code"] == "method_not_allowed"
    assert client.get("/static/x.js").status_code == 404


def test_unexpected_error_is_generic(app):
    @app.get("/api/v1/boom")
    def boom():
        raise RuntimeError("secret-detail-" + URI)

    r = app.test_client().get("/api/v1/boom")
    assert r.status_code == 500
    assert "secret-detail" not in r.get_data(as_text=True) and "pa55word" not in r.get_data(as_text=True)
    assert valid(r)["error"]["code"] == "internal_error"


def test_payload_too_large(app):
    @app.post("/api/v1/echo")
    def echo():
        from flask import request
        return request.get_data()

    r = app.test_client().post("/api/v1/echo", data=b"x" * (1024 * 1024 + 10))
    assert r.status_code == 413 and valid(r)["error"]["code"] == "payload_too_large"


def test_request_id_passthrough_and_rejection(client):
    assert client.get("/api/v1/health", headers={"X-Request-ID": "abc-12345678"}).headers["X-Request-ID"] == "abc-12345678"
    bad = client.get("/api/v1/health", headers={"X-Request-ID": "bad id"}).headers["X-Request-ID"]
    assert bad != "bad id" and len(bad) == 32


def test_cors_allowed_denied_and_preflight(client):
    ok = client.get("/api/v1/health", headers={"Origin": "http://localhost:3000"})
    assert ok.headers["Access-Control-Allow-Origin"] == "http://localhost:3000"
    assert "Access-Control-Allow-Origin" not in client.get("/api/v1/health", headers={"Origin": "http://evil.example"}).headers
    pre = client.options("/api/v1/health", headers={"Origin": "http://localhost:3000"})
    assert pre.status_code == 204 and "Access-Control-Allow-Methods" in pre.headers


def test_internal_ping_auth(client):
    assert client.get("/api/v1/internal/ping").status_code == 401
    assert client.get("/api/v1/internal/ping", headers={"X-Internal-Secret": "wrong"}).status_code == 401
    r = client.get("/api/v1/internal/ping", headers={"X-Internal-Secret": INTERNAL})
    assert r.status_code == 200 and valid(r)["data"] == {"pong": True}


def test_no_secret_in_any_response(client):
    text = ""
    for path in ("/api/v1/health", "/api/v1/health/ready", "/", "/api/v1/internal/ping"):
        r = client.get(path)
        text += r.get_data(as_text=True) + str(dict(r.headers))
    for secret in (SECRET, INTERNAL, "pa55word", URI):
        assert secret not in text

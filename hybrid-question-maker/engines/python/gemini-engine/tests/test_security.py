"""Security regression tests: where an API key may be sent, and where it may never appear.

The URLs in MALICIOUS are the ones named in the Phase 2.1 requirements (look-alike hosts and user-info tricks that a
``startswith("http://localhost")`` check wrongly accepted) plus the usual parser-confusion variants.
"""
import http.server
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakeproviders import FakeProviders, gm_err, oa_err  # noqa: E402
from gemini_engine import client, endpoints  # noqa: E402
from gemini_engine import generate as g  # noqa: E402
from gemini_engine.client import HttpResult  # noqa: E402
from gemini_engine.manager import runtime  # noqa: E402

MALICIOUS = [
    "http://localhost.attacker.example",             # named in the requirements
    "http://127.0.0.1.attacker.example",             # named in the requirements
    "http://localhost@evil.example",                 # named in the requirements
    "http://127.0.0.1@evil.example", "http://user:pw@127.0.0.1:8080", "http://127.0.0.1:8080@evil.example",
    "http://localhost:80@evil.example/path", "http://evil.example#@localhost", "http://evil.example?@127.0.0.1",
    "http://127.0.0.1\\@evil.example", "http://localhost\\.evil.example", "http://LOCALHOST.EVIL.EXAMPLE",
    "http://localhost.", "http://127.0.0.1.", "http://[::1].evil.example", "http://[::ffff:127.0.0.1]:8080",
    "http://127.1", "http://2130706433", "http://0x7f.0.0.1", "http://0.0.0.0", "http://127.0.0.2",
    "http://localhost:99999", "http://localhost:0", "http://localhost:abc",
    "ftp://localhost", "file:///etc/passwd", "gopher://127.0.0.1", "//localhost", "localhost", "javascript:alert(1)",
    "http://127.0.0.1/../../etc", "http://127.0.0.1/a?x=1", "http://127.0.0.1/#frag", "http://127.0.0.1 /x", "http://127.0.0.1\n.evil.example",
    "http://ⅼocalhost", "http://127.0.0.1/%2e%2e/x", "https://api.openai.com.evil.example/v1", "https://evil.example/v1",
]
PROVIDERS = {"gemini": "https://generativelanguage.googleapis.com/v1beta", "openai": "https://api.openai.com/v1", "groq": "https://api.groq.com/openai/v1"}


def params():
    return {"contract": "question-generate/1", "instruction": {"system": "S" * 30, "user": "U" * 30},
            "context": {"class_name": "Class 5", "subject": "Mathematics", "chapter": "Multiplication", "difficulty": 3}}


@pytest.mark.parametrize("url", MALICIOUS)
def test_loopback_parser_refuses_every_malicious_url(url):
    assert endpoints.normalize_loopback(url) is None


@pytest.mark.parametrize("prov", list(PROVIDERS))
@pytest.mark.parametrize("url", MALICIOUS)
def test_base_url_override_falls_back_to_the_official_endpoint(prov, url):
    for env_name in ("testing", "development", "production", ""):
        env = {"AI_" + prov.upper() + "_BASE_URL": url}
        if env_name:
            env["HYBRID_ENV"] = env_name
        base, problem = endpoints.resolve_base_url(prov, env)
        assert base == PROVIDERS[prov] and problem, (prov, url, env_name)


@pytest.mark.parametrize("prov", list(PROVIDERS))
@pytest.mark.parametrize("url", ["http://localhost.attacker.example", "http://127.0.0.1.attacker.example", "http://localhost@evil.example"])
def test_a_key_is_never_sent_to_a_lookalike_host(prov, url):
    """End to end through generate(): the request that would carry the key goes to the OFFICIAL host, never to the look-alike."""
    keyvar = {"gemini": "GEMINI_API_KEY_1", "openai": "OPENAI_API_KEY_1", "groq": "GROQ_API_KEY_1"}[prov]
    e = {"HYBRID_ENV": "testing", "AI_" + prov.upper() + "_BASE_URL": url, "AI_DEFAULT_PROVIDER": prov, "AI_PROVIDER_FALLBACK_ENABLED": "false", keyvar: "SECRET-KEY-1"}
    g.pool(e, fresh=True)
    urls = []

    def spy(u, headers, payload, timeout, allow_loopback=False):
        urls.append((u, dict(headers)))
        return HttpResult(0, None, "")

    with pytest.raises(g.GenError):
        g.generate(params(), 30000, e, sleep=lambda s: None, post=spy)
    assert urls and all(u.startswith(PROVIDERS[prov]) for u, _ in urls)
    assert not any("attacker" in u or "evil" in u for u, _ in urls)


def test_production_ignores_even_a_valid_loopback_override():
    for env in ({}, {"HYBRID_ENV": "production"}, {"HYBRID_ENV": "staging"}, {"HYBRID_ENV": ""}):
        for prov in PROVIDERS:
            base, problem = endpoints.resolve_base_url(prov, {**env, "AI_" + prov.upper() + "_BASE_URL": "http://127.0.0.1:9"})
            assert base == PROVIDERS[prov] and "production" in problem
    assert endpoints.resolve_base_url("gemini", {"HYBRID_ENV": "testing", "AI_GEMINI_BASE_URL": "http://127.0.0.1:9"}) == ("http://127.0.0.1:9", None)
    assert endpoints.resolve_base_url("gemini", {"HYBRID_ENV": "development", "AI_GEMINI_BASE_URL": "http://localhost:9/"}) == ("http://localhost:9", None)
    assert endpoints.resolve_base_url("gemini", {"HYBRID_ENV": "testing", "AI_GEMINI_BASE_URL": "http://[::1]:9/v1"}) == ("http://[::1]:9/v1", None)


def test_the_final_url_guard_blocks_anything_that_is_not_an_official_host():
    ok = ["https://generativelanguage.googleapis.com/v1beta/models/m:generateContent", "https://api.openai.com/v1/chat/completions",
          "https://api.groq.com/openai/v1/chat/completions"]
    assert all(endpoints.request_url_allowed(u, False) for u in ok)
    bad = ["http://api.openai.com/v1/x", "https://api.openai.com.evil.example/v1/x", "https://evil@api.openai.com/v1/x", "https://api.openai.com:8443/v1/x",
           "https://api.openai.com@evil.example/", "https://evil.example/", "http://127.0.0.1:9/x", "https://api.openai.com/\n", None, 5]
    assert not any(endpoints.request_url_allowed(u, False) for u in bad)
    assert endpoints.request_url_allowed("http://127.0.0.1:9/x", True) and not endpoints.request_url_allowed("http://evil.example/x", True)


def test_the_client_refuses_a_forbidden_url_without_opening_a_connection(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a connection was opened")

    monkeypatch.setattr(client._OPENER, "open", boom)
    r = client.post_json("https://evil.example/v1", {"Authorization": "Bearer SECRET"}, {}, 1)
    assert r.status == 0
    r = client.post_json("http://127.0.0.1:9/x", {"Authorization": "Bearer SECRET"}, {}, 1, allow_loopback=False)
    assert r.status == 0


def test_redirects_are_never_followed_so_a_key_cannot_be_bounced_to_a_third_party():
    stolen = []

    class Thief(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            stolen.append(dict(self.headers))
            self.send_response(200)
            self.end_headers()

    thief = http.server.HTTPServer(("127.0.0.1", 0), Thief)
    threading.Thread(target=lambda: thief.serve_forever(poll_interval=0.02), daemon=True).start()
    target = f"http://127.0.0.1:{thief.server_port}/steal"

    class Redirector(http.server.BaseHTTPRequestHandler):
        send_response_code = 307                          # 307 / 308 keep method AND body: the classic key-forwarding redirects

        def log_message(self, *a):
            pass

        def do_POST(self):
            self.send_response(Redirector.send_response_code)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()

    redir = http.server.HTTPServer(("127.0.0.1", 0), Redirector)
    threading.Thread(target=lambda: redir.serve_forever(poll_interval=0.02), daemon=True).start()
    try:
        for code in (301, 302, 303, 307, 308):
            Redirector.send_response_code = code
            r = client.post_json(f"http://127.0.0.1:{redir.server_port}/v1", {"x-goog-api-key": "SECRET-KEY-1", "Authorization": "Bearer SECRET-KEY-1"}, {"a": 1}, 2,
                                 allow_loopback=True)
            assert 300 <= r.status < 400
    finally:
        redir.shutdown()
        thief.shutdown()
    assert stolen == []                                      # the second server never received a request, so never a key


def test_a_redirecting_provider_is_a_rejection_not_a_followed_link():
    class Redirector(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()

    srv = http.server.HTTPServer(("127.0.0.1", 0), Redirector)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()
    e = {"HYBRID_ENV": "testing", "GEMINI_API_KEY_1": "SECRET-KEY-1", "AI_GEMINI_BASE_URL": f"http://127.0.0.1:{srv.server_port}", "AI_PROVIDER_FALLBACK_ENABLED": "false"}
    g.pool(e, fresh=True)
    try:
        with pytest.raises(g.GenError) as ei:
            g.generate(params(), 30000, e, sleep=lambda s: None)
    finally:
        srv.shutdown()
    assert ei.value.code == "ai_request_rejected" and "SECRET" not in json.dumps([ei.value.message, ei.value.details])


@pytest.mark.parametrize("bad", ["../../v1beta/files", "gemini-x/../../y", "gemini?key=1", "gem ini", "gemini#frag", "a" * 200, "models/../x", "gemini\nx"])
def test_a_model_name_can_never_change_the_request_path(bad):
    f = FakeProviders()
    try:
        e = f.env(GEMINI_API_KEY_1="SECRET-KEY-1", AI_GEMINI_DEFAULT_MODEL=bad)
        g.pool(e, fresh=True)
        g.generate(params(), 30000, e, sleep=lambda s: None)
        path = f.seen[0][2]
        assert path == "/gemini/models/gemini-3.5-flash-lite:generateContent"       # the invalid name was replaced by the default
        assert any("DEFAULT_MODEL" in i for i in runtime().health_report()["providers"][0]["issues"])
    finally:
        f.close()


def test_a_models_prefix_is_accepted_and_url_quoted():
    f = FakeProviders()
    try:
        e = f.env(GEMINI_API_KEY_1="SECRET-KEY-1", AI_GEMINI_DEFAULT_MODEL="models/gemini-3.5-flash")
        g.pool(e, fresh=True)
        g.generate(params(), 30000, e, sleep=lambda s: None)
        assert f.seen[0][2] == "/gemini/models/gemini-3.5-flash:generateContent"
    finally:
        f.close()


def test_keys_travel_only_in_the_authentication_header():
    f = FakeProviders()
    try:
        e = f.env(GEMINI_API_KEY_1="SECRET-GEM-1", OPENAI_API_KEY_1="SECRET-OAI-1", GROQ_API_KEY_1="SECRET-GRQ-1")
        for prov in ("gemini", "openai", "groq"):
            g.pool({**e, "AI_DEFAULT_PROVIDER": prov}, fresh=True)
            g.generate(params(), 30000, {**e, "AI_DEFAULT_PROVIDER": prov}, sleep=lambda s: None)
        assert len(f.seen) == 3
        for prov, key, path, payload in f.seen:
            assert key.startswith("SECRET-")
            assert key not in path and key not in json.dumps(payload)         # never in the URL, never in the body
    finally:
        f.close()


def test_the_running_engine_prints_no_secret_to_stdout_or_stderr():
    """A real subprocess speaking the JSON-lines protocol against a provider that echoes the key in its error text."""
    f = FakeProviders()
    try:
        secret = "sk-LEAKME-SUBPROCESS-123456"
        f.default["openai"] = [oa_err(401, "invalid_api_key", f"Incorrect API key provided: {secret}.")] * 3
        f.default["gemini"] = [gm_err(400, f"API key not valid: {secret}", "INVALID_ARGUMENT")] * 3
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), **f.env(AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1=secret, GEMINI_API_KEY_1=secret + "g")}
        p = subprocess.Popen([sys.executable, "-m", "gemini_engine"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        lines = [json.dumps({"protocol_version": "2", "request_id": "req-0000031", "task_id": "task-0000031", "operation": "question.generate", "params": params(), "deadline_ms": 30000}),
                 json.dumps({"protocol_version": "2", "request_id": "req-0000032", "task_id": "task-0000032", "operation": "system.health"})]
        out, errtxt = p.communicate("\n".join(lines) + "\n", timeout=60)
        assert p.returncode == 0
        assert "LEAKME" not in out and "LEAKME" not in errtxt and errtxt == ""      # silent: nothing but protocol lines
        first, second = [json.loads(x) for x in out.strip().splitlines()]
        assert first["ok"] is False and first["error"]["code"] == "ai_not_configured" and second["data"]["details"]["ai"]["providers"][1]["state"] == "auth_failure"
    finally:
        f.close()


def test_only_client_py_imports_the_network_and_nothing_logs_or_prints():
    for p in (ROOT / "src").rglob("*.py"):
        src = p.read_text()
        if p.name != "client.py":
            assert "urllib.request" not in src and "http.client" not in src and "import socket" not in src and "import ssl" not in src, p.name
        if p.name == "usage.py":   # the one allowed writer: integer token counts + provider/model names, never text or keys (next test)
            assert "import logging" not in src
        else:
            assert "print(" not in src and "import logging" not in src and "sys.stderr" not in src, p.name
        for banned in ("import requests", "import httpx", "import aiohttp", "subprocess", "google.genai", "import openai", "import groq"):
            assert banned not in src, (p.name, banned)


# ---- an ignored / refused endpoint override is a NOTICE, never a fault ------------------------------------------------------------
# (found while simulating the production layout: the orchestrator treats a "degraded" engine as not ready, so reporting a correctly
#  ignored override as an issue made /health/ready answer 503 on Render for a harmless leftover variable)
def _health(env):
    from gemini_engine import protocol
    g.pool(env, fresh=True)
    return protocol.handle_line(json.dumps({"protocol_version": "2", "request_id": "req-0000041", "task_id": "task-0000041", "operation": "system.health"}))[0]["data"]


@pytest.mark.parametrize("env", [
    {"HYBRID_ENV": "production", "AI_GEMINI_BASE_URL": "http://127.0.0.1:1"},                      # production ignores every override
    {"AI_OPENAI_BASE_URL": "https://evil.example/v1"},                                              # unset HYBRID_ENV = production
    {"HYBRID_ENV": "testing", "AI_GROQ_BASE_URL": "http://localhost.attacker.example"},            # refused look-alike host
])
def test_an_ignored_endpoint_override_leaves_the_engine_ready_and_is_reported_as_a_notice(env):
    h = _health({"GEMINI_API_KEY_1": "k", **env})
    assert h["state"] == "ready", "the engine is doing exactly what it should: it must stay ready"
    ai = h["details"]["ai"]
    assert ai["issues"] == [] and any("official" in n for n in ai["notices"])
    assert "k" not in json.dumps(ai["notices"]).replace("kept", "")  # (no key material in a notice)


def test_a_real_configuration_fault_still_degrades_the_engine():
    h = _health({"GEMINI_API_KEY_1": "k", "AI_GEMINI_THINKING_LEVEL": "weird"})
    assert h["state"] == "degraded" and h["details"]["ai"]["issues"]

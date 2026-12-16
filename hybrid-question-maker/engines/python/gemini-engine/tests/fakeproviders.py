"""One local HTTP server that imitates the REST formats of Gemini, OpenAI and Groq (the real wire shapes, including how each of them
reports quota, bad keys and bad models). Deterministic, no network, no credentials: every provider test in this suite runs against it.

The live services are NOT contacted by any test in this repository.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

GOOD = {"question_text": "What is 12 x 7?", "options": {"A": "74", "B": "84", "C": "94", "D": "82"}, "correct_option": "B",
        "explanation": "12 x 7 = 84.", "check": {"kind": "value", "expression": "12*7"}}


def gm_ok(obj=GOOD, finish="STOP"):
    text = obj if isinstance(obj, str) else json.dumps(obj)
    return 200, {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": finish}]}


def gm_err(status, message="error", state="", details=None):
    return status, {"error": {"code": status, "message": message, "status": state, "details": details or []}}


def oa_ok(obj=GOOD, finish="stop", message_extra=None):
    text = obj if isinstance(obj, str) else json.dumps(obj)
    msg = {"role": "assistant", "content": text, **(message_extra or {})}
    return 200, {"choices": [{"index": 0, "message": msg, "finish_reason": finish}]}


def oa_err(status, code="", message="error", param=None):
    return status, {"error": {"message": message, "type": "invalid_request_error", "param": param, "code": code}}


class FakeProviders:
    """script[(provider, key)] -> list of (status, body[, headers]); default[provider] -> list used when a key has no script;
    when both are empty the provider answers with a valid question in its own format."""

    def __init__(self):
        self.script = {}
        self.default = {}
        self.seen = []          # (provider, key, path, payload)
        self.srv = HTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=lambda: self.srv.serve_forever(poll_interval=0.02), daemon=True).start()

    def env(self, **extra):
        return {"HYBRID_ENV": "testing", "AI_GEMINI_BASE_URL": self.url + "/gemini", "AI_OPENAI_BASE_URL": self.url + "/openai",
                "AI_GROQ_BASE_URL": self.url + "/groq", "AI_GEMINI_DEFAULT_MODEL": "gemini-test", "AI_OPENAI_DEFAULT_MODEL": "gpt-test",
                "AI_GROQ_DEFAULT_MODEL": "groq-test", **extra}

    def calls(self, provider=None):
        return [s for s in self.seen if provider is None or s[0] == provider]

    def keys_used(self, provider):
        return [k for p, k, _, _ in self.seen if p == provider]

    def _handler(self):
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(n) or b"{}")
                provider = self.path.strip("/").split("/")[0]
                auth = self.headers.get("Authorization", "")
                key = self.headers.get("x-goog-api-key") or (auth[7:] if auth.startswith("Bearer ") else None)
                fake.seen.append((provider, key, self.path, payload))
                q = fake.script.get((provider, key)) or fake.default.get(provider)
                if q:
                    item = q.pop(0)
                else:
                    item = gm_ok() if provider == "gemini" else oa_ok()
                status, body = item[0], item[1]
                extra = item[2] if len(item) > 2 else {}
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

        return H

    def close(self):
        self.srv.shutdown()

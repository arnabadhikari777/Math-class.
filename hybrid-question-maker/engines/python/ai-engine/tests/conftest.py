import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeProviderServer:
    """A real local HTTP server speaking the three provider wire formats (not a mock of the HTTP layer)."""

    def __init__(self):
        self.requests = []          # (path, headers, body)
        self.script = {}            # path suffix -> list of (status, body) consumed in order; last one repeats
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _serve(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null") if n else None
                outer.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                for suffix, queue in outer.script.items():
                    if self.path.endswith(suffix):
                        status, payload = queue.pop(0) if len(queue) > 1 else queue[0]
                        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                        self.send_response(status)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
                self.send_response(404)
                self.end_headers()

            do_GET = do_POST = _serve

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture()
def server():
    s = FakeProviderServer()
    yield s
    s.close()


def openai_reply(obj_or_text):
    text = obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text)
    return {"model": "gpt-test", "choices": [{"message": {"role": "assistant", "content": text}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

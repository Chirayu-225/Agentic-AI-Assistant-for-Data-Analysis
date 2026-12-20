"""A scripted fake of an OpenAI-style /chat/completions endpoint, for tests of the fallback provider.

Each request gets the next scripted reply (status, headers, body); when the script runs out, the last reply
repeats. Set `responder` (prompt -> reply) to answer by what was asked instead. Binds to an ephemeral port on 127.0.0.1, so it never touches a real service or the ports other projects use.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OK_BODY = {"choices": [{"message": {"role": "assistant", "content": "from gemini"}, "finish_reason": "stop"}],
           "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def ok(text: str = "from gemini") -> tuple:
    return (200, {}, {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                      "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


def error(status: int, message: str = "error", headers: dict | None = None, body_extra: dict | None = None) -> tuple:
    body = {"error": {"code": status, "message": message, "status": "ERR"}}
    if body_extra:
        body["error"].update(body_extra)
    return (status, headers or {}, body)


class ScriptedServer:
    def __init__(self):
        self.script: list[tuple] = []
        self.requests: list[dict] = []
        self.delay = 0.0
        self.responder = None
        self._wake = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                n = len(owner.requests)
                owner.requests.append({"path": self.path, "model": body.get("model"), "has_auth": bool(self.headers.get("Authorization"))})
                if owner.delay:
                    owner._wake.wait(owner.delay)
                if owner.responder:
                    reply = owner.responder(body["messages"][0]["content"])
                else:
                    reply = owner.script[min(n, len(owner.script) - 1)] if owner.script else ok()
                status, headers, payload = reply
                data = json.dumps(payload).encode()
                try:
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass   # the client gave up (timeout test)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reset(self, *script: tuple, delay: float = 0.0) -> None:
        self.script = list(script)
        self.requests.clear()
        self.delay = delay

    @property
    def count(self) -> int:
        return len(self.requests)

    def stop(self) -> None:
        self._wake.set()
        self.server.shutdown()
        self.server.server_close()

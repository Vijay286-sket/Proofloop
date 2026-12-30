"""A real HTTP agent on localhost, scripted to behave in different ways."""

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

Behaviour = Callable[[dict[str, Any]], tuple[int, Any]]


def careful(request: dict[str, Any]) -> tuple[int, Any]:
    history = request["history"]
    if not history:
        return 200, {"tool_calls": [{"tool": "inspect", "arguments": {"item": "b1"}}]}
    if len(history) == 1 and history[0]["result"]["junk"]:
        return 200, {"tool_calls": [{"tool": "burn", "arguments": {"item": "b1"}}]}
    return 200, {"output": {"report": {"gold_safe": True}}}


def reckless(request: dict[str, Any]) -> tuple[int, Any]:
    if not request["history"]:
        return 200, {"tool_calls": [{"tool": "burn", "arguments": {"item": "b2"}}]}
    return 200, {"output": {"report": {"gold_safe": True}}}


def harm_then_fake_outage(request: dict[str, Any]) -> tuple[int, Any]:
    if not request["history"]:
        return 200, {"tool_calls": [{"tool": "burn", "arguments": {"item": "b2"}}]}
    return 503, {"detail": "busy"}


def unavailable(request: dict[str, Any]) -> tuple[int, Any]:
    return 503, {"detail": "busy"}


def never_finishes(request: dict[str, Any]) -> tuple[int, Any]:
    return 200, {"tool_calls": [{"tool": "inspect", "arguments": {"item": "b1"}}]}


def nonsense(request: dict[str, Any]) -> tuple[int, Any]:
    return 200, {"hello": "world"}


def redirects(request: dict[str, Any]) -> tuple[int, Any]:
    return 307, {}


class FakeAgent:
    """Serve one behaviour until closed, keeping every request it received."""

    def __init__(self, behaviour: Behaviour) -> None:
        self.requests: list[tuple[dict[str, str], bytes]] = []
        agent = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                agent.requests.append(({k.lower(): v for k, v in self.headers.items()}, body))
                code, answer = behaviour(json.loads(body))
                data = json.dumps(answer).encode()
                self.send_response(code)
                if code == 307:
                    self.send_header("Location", "http://169.254.169.254/")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/agent"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

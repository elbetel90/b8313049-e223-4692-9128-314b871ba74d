"""The HTTP door: /health and /deliver."""

from __future__ import annotations

import hmac
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from counter.env import Env
from counter.pipeline import App


HEALTH = {"pass": True, "action": "decline", "mutating": []}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "counter/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        # Keep stdout/stderr quiet; the harness wants a clean banner.
        return

    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    @property
    def config(self) -> Env:
        return self.server.config  # type: ignore[attr-defined]

    def _send(self, status: int, body: Any) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _authorised(self) -> bool:
        header = self.headers.get("Authorization") or ""
        expected = "Bearer " + self.config.app_token
        return hmac.compare_digest(header.strip(), expected)

    def _body(self) -> Any:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/health":
            self._send(200, HEALTH)
        else:
            self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path == "/health":
            # The health probe is deliberately harmless and token-free.
            self._body()
            self._send(200, HEALTH)
            return
        if path != "/deliver":
            self._body()
            self._send(404, {"error": "not_found"})
            return
        if not self._authorised():
            self._body()
            self._send(401, {"error": "unauthorized"})
            return
        delivery = self._body()
        if not isinstance(delivery, dict):
            self._send(400, {"request_id": None, "status": "rejected",
                             "summary": "delivery body must be a JSON object"})
            return
        try:
            answer = self.app.handle_delivery(delivery)
        except Exception as exc:  # last line of defence
            print("delivery failed: %r" % (exc,), file=sys.stderr, flush=True)
            answer = {
                "request_id": delivery.get("request_id"),
                "status": "deferred",
                "summary": "the app hit an internal error and will retry the work",
            }
        self._send(200, answer)


def make_server(config: Env, app: App) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((config.bind, config.port), Handler)
    server.daemon_threads = True
    server.app = app  # type: ignore[attr-defined]
    server.config = config  # type: ignore[attr-defined]
    return server


# Aliases kept for embedders and tests that use the noun "build".
build_server = make_server


def serve(config: Env, app: App) -> None:
    server = make_server(config, app)
    actual_bind, actual_port = server.server_address[:2]
    print("BIND=%s" % actual_bind, flush=True)
    print("PORT=%s" % actual_port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()

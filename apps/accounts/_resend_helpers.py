"""A local stand-in for Resend's email API (K127): a real HTTP server on
localhost that records every request and answers what the test scripted.
Like Resend, it refuses a second request with a key it already accepted
(409 invalid_idempotent_request): the payload of a resent reset email
differs (its token carries a timestamp)."""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

API_KEY = "re_test_key_k127"  # pragma: allowlist secret


@dataclass(frozen=True)
class Reply:
    """What the fake answers to one request. A delay past the client's
    timeout is a response lost after Resend accepted the email.

    `reason` is the HTTP reason phrase. `headers` are extra response
    headers. Tests use both to prove the client does not keep them."""

    status: int = 200
    body: dict[str, Any] | list[Any] | str = field(default_factory=lambda: {"id": "email-1"})
    delay: float = 0.0
    reason: str = ""
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Received:
    path: str
    headers: dict[str, str]
    body: dict[str, Any]


@dataclass
class FakeResend:
    url: str = ""
    replies: list[Reply] = field(default_factory=list)
    requests: list[Received] = field(default_factory=list)
    accepted: list[Received] = field(default_factory=list)

    def answer(self, request: Received) -> Reply:
        key = request.headers.get("Idempotency-Key")
        if key and key in {r.headers.get("Idempotency-Key") for r in self.accepted}:
            return Reply(409, {"name": "invalid_idempotent_request", "message": "Same key."})
        reply = self.replies.pop(0) if self.replies else Reply()
        if reply.status == 200:
            self.accepted.append(request)
        return reply


def _handler(fake: FakeResend) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        scripted_server = ""

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            request = Received(self.path, dict(self.headers), json.loads(raw))
            fake.requests.append(request)
            reply = fake.answer(request)
            time.sleep(reply.delay)
            payload = reply.body if isinstance(reply.body, str) else json.dumps(reply.body)
            self.scripted_server = reply.headers.get("Server", "")
            self.send_response(reply.status, reply.reason or None)
            for name, value in reply.headers.items():
                if name != "Server":
                    self.send_header(name, value)
            if reply.status == 302:
                self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload.encode())

        def version_string(self) -> str:
            # `Server` comes from here, not send_header: a scripted Server
            # header would otherwise be a second one, after BaseHTTP's.
            return self.scripted_server or super().version_string()

        def log_message(self, *args: object) -> None:
            return None

    return Handler


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request: object, client_address: object) -> None:
        # A delayed reply writes to a client that already timed out and
        # hung up (BrokenPipeError): expected in the timeout tests.
        return None


@contextmanager
def serving() -> Iterator[FakeResend]:
    fake = FakeResend()
    httpd = _QuietServer(("127.0.0.1", 0), _handler(fake))
    fake.url = f"http://127.0.0.1:{httpd.server_address[1]}/emails"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        httpd.shutdown()
        httpd.server_close()

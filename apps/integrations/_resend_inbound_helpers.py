"""A local stand-in for Resend's Receiving API (K136.2): a real HTTP server
on localhost that answers GETs with what the test scripted per path and
records each request. Only Resend itself is replaced."""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass(frozen=True)
class Answer:
    status: int = 200
    # Any: a JSON document, or raw bytes sent as they are.
    body: Any = field(default_factory=dict)
    delay: float = 0.0
    location: str = ""


@dataclass(frozen=True)
class Asked:
    path: str
    headers: dict[str, str]


@dataclass
class FakeInbound:
    url: str = ""
    answers: dict[str, Answer] = field(default_factory=dict)
    asked: list[Asked] = field(default_factory=list)


def _handler(fake: FakeInbound) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            fake.asked.append(Asked(self.path, dict(self.headers)))
            answer = fake.answers.get(self.path, Answer(404, {"name": "not_found"}))
            time.sleep(answer.delay)
            body = answer.body
            payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(answer.status)
            if answer.location:
                self.send_header("Location", answer.location)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: object) -> None:
            return None

    return Handler


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request: object, client_address: object) -> None:
        # A delayed answer writes to a client that already timed out.
        return None


@contextmanager
def serving() -> Iterator[FakeInbound]:
    fake = FakeInbound()
    httpd = _QuietServer(("127.0.0.1", 0), _handler(fake))
    fake.url = f"http://127.0.0.1:{httpd.server_address[1]}"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        httpd.shutdown()
        httpd.server_close()

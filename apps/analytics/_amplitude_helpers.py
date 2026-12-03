"""A local stand-in for Amplitude's HTTP API v2 (K206): a real HTTP server
on localhost that records every request and answers the scripted statuses
in order (200 once they run out). A delay past the client's timeout is a
response lost after Amplitude took the event."""

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass(frozen=True)
class Reply:
    status: int = 200
    delay: float = 0.0


@dataclass
class FakeAmplitude:
    url: str = ""
    replies: list[Reply] = field(default_factory=list)
    # Any: the JSON body as the client sent it.
    requests: list[dict[str, Any]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)

    @property
    def events(self) -> list[dict[str, Any]]:
        return [event for body in self.requests for event in body["events"]]


def _handler(fake: FakeAmplitude) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            fake.requests.append(json.loads(raw))
            fake.headers.append(dict(self.headers))
            reply = fake.replies.pop(0) if fake.replies else Reply()
            time.sleep(reply.delay)
            # Amplitude's error bodies echo parts of the request; the client
            # must not keep them.
            payload = json.dumps({"code": reply.status, "error": "echo amp_test_key_k206"})
            self.send_response(reply.status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload.encode())

        def log_message(self, *args: object) -> None:
            return None

    return Handler


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request: object, client_address: object) -> None:
        # A delayed reply writes to a client that already hung up: expected
        # in the timeout test.
        return None


@contextmanager
def serving() -> Iterator[FakeAmplitude]:
    fake = FakeAmplitude()
    httpd = _QuietServer(("127.0.0.1", 0), _handler(fake))
    fake.url = f"http://127.0.0.1:{httpd.server_address[1]}/2/httpapi"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        httpd.shutdown()
        httpd.server_close()

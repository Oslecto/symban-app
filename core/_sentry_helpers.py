"""Test helpers for error reporting (K128): Sentry with a transport that
keeps events in memory, and requests through the real ASGI handler. Shared
by core/test_observability.py and the endpoints that must prove nothing
secret reaches Sentry (K134.3)."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import sentry_sdk
from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from django.core.asgi import get_asgi_application
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from core.observability import init_sentry


class RecordingTransport(Transport):
    """Keeps every envelope the SDK would send; nothing leaves the process."""

    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)


@contextmanager
def recording_sentry() -> Iterator[Callable[[], list[dict[str, Any]]]]:
    """Production's init_sentry with a fake DSN and transport; off again after."""
    transport = RecordingTransport()
    # Breadcrumbs live on the process's isolation scope across SDK inits.
    sentry_sdk.get_isolation_scope().clear_breadcrumbs()
    init_sentry(
        dsn="https://public@sentry.invalid/1",
        release="0123abc",
        environment="production",
        service="web",
        transport=transport,
    )

    def events() -> list[dict[str, Any]]:
        sentry_sdk.flush()
        found = (envelope.get_event() for envelope in transport.envelopes)
        return [dict(event) for event in found if event is not None]

    try:
        yield events
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)
        sentry_sdk.get_global_scope().remove_tag("service")


def asgi_request(
    method: str, path: str, *, host: str = "testserver", body: bytes = b"", **headers: str
) -> int:
    """One request through Django's real ASGI handler, as uvicorn runs it in
    production (config/asgi.py). The test Client skips the handler Sentry
    wraps, so its events would lack the request URL and headers."""
    query = path.partition("?")[2]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path.partition("?")[0],
        "raw_path": path.partition("?")[0].encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": [
            (b"host", host.encode()),
            *(
                (name.replace("_", "-").lower().encode(), value.encode())
                for name, value in headers.items()
            ),
        ],
        "client": ("203.0.113.9", 4321),
        "server": ("testserver", 80),
    }

    async def run() -> int:
        communicator = ApplicationCommunicator(get_asgi_application(), scope)
        await communicator.send_input({"type": "http.request", "body": body})
        start = await communicator.receive_output(timeout=5)
        await communicator.wait(timeout=5)
        return int(start["status"])

    return async_to_sync(run)()

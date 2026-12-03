"""The ASGI entry point the web process serves (K38.1, scripts/entrypoint.sh).

Driven with raw ASGI messages, the way uvicorn calls it, so these tests
exercise config.asgi itself and not Django's test client (which builds its
own handler).
"""

import asyncio
import importlib
import sys

import pytest
from asgiref.testing import ApplicationCommunicator
from django.test import override_settings

from config import asgi
from config.asgi import application


def _request(method: str, path: str, headers: list[tuple[bytes, bytes]] | None = None) -> dict:
    """One HTTP request through config.asgi.application: its status,
    headers and body."""

    async def run() -> dict:
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [(b"host", b"localhost"), *(headers or [])],
            "client": ("127.0.0.1", 50000),
            "server": ("localhost", 8000),
        }
        communicator = ApplicationCommunicator(application, scope)
        await communicator.send_input({"type": "http.request", "body": b"", "more_body": False})
        start = await communicator.receive_output(timeout=5)
        body = b""
        while True:
            message = await communicator.receive_output(timeout=5)
            body += message.get("body", b"")
            if not message.get("more_body", False):
                break
        return {
            "status": start["status"],
            "headers": {k.lower(): v for k, v in start["headers"]},
            "body": body,
        }

    return asyncio.run(run())


@pytest.mark.integration
class TestAsgiApplication:
    def test_serves_the_health_check(self) -> None:
        response = _request("GET", "/healthz")

        assert (response["status"], response["body"]) == (200, b"ok")

    def test_sends_an_anonymous_visitor_to_the_login(self) -> None:
        response = _request("GET", "/boards/new/")

        assert response["status"] == 302
        assert response["headers"][b"location"] == b"/login/?next=/boards/new/"

    def test_asks_mcp_callers_for_a_token(self) -> None:
        response = _request("POST", "/mcp", [(b"content-type", b"application/json")])

        assert response["status"] == 401
        # K107: the challenge starts with the realm, then the OAuth metadata.
        assert response["headers"][b"www-authenticate"].startswith(b'Bearer realm="Symban"')


@pytest.mark.integration
class TestWebsocketRoute:
    def test_is_mounted_with_a_channel_layer(self) -> None:
        # The dev settings the suite runs on have the in-memory layer.
        assert application.application_mapping["websocket"] is not asgi.refuse_websocket

    def test_is_refused_without_one(self) -> None:
        original = sys.modules.pop("config.asgi")
        try:
            with override_settings(CHANNEL_LAYERS={}):
                bare = importlib.import_module("config.asgi")
        finally:
            sys.modules["config.asgi"] = original

        async def handshake() -> dict:
            communicator = ApplicationCommunicator(
                bare.application, {"type": "websocket", "path": "/ws/b/1/", "headers": []}
            )
            await communicator.send_input({"type": "websocket.connect"})
            return await communicator.receive_output(timeout=2)

        assert bare.application.application_mapping["websocket"] is bare.refuse_websocket
        assert asyncio.run(handshake()) == {"type": "websocket.close"}

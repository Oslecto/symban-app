import socket
from typing import Any

import pytest

from apps.agents.domain.exceptions import WebhookHostUnresolvable
from apps.agents.domain.webhooks import WebhookTarget
from apps.agents.gateways import webhook_host_gateway


def _info(address: str, port: int) -> tuple[Any, ...]:
    # The shape getaddrinfo returns: (family, type, proto, canonname, sockaddr).
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))


@pytest.mark.integration
class TestResolve:
    def test_returns_each_address_once_in_resolver_order(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[tuple[object, ...]] = []

        def fake_getaddrinfo(host: str, port: int, **kwargs: object) -> list[tuple[Any, ...]]:
            calls.append((host, port, kwargs))
            return [
                _info("203.0.113.9", port),
                _info("93.184.215.14", port),
                _info("203.0.113.9", port),
            ]

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

        addresses = webhook_host_gateway.resolve(WebhookTarget("agent.example.com", 8443))

        assert addresses == ["203.0.113.9", "93.184.215.14"]
        assert calls == [("agent.example.com", 8443, {"type": socket.SOCK_STREAM})]

    def test_resolves_an_ip_literal_to_itself(self) -> None:
        # No network: getaddrinfo answers numeric hosts locally.
        assert webhook_host_gateway.resolve(WebhookTarget("127.0.0.1", 80)) == ["127.0.0.1"]

    @pytest.mark.parametrize(
        "error", [socket.gaierror(socket.EAI_NONAME, "unknown"), UnicodeError("label too long")]
    )
    def test_translates_a_lookup_failure(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        def failing(*args: object, **kwargs: object) -> list[tuple[Any, ...]]:
            raise error

        monkeypatch.setattr(socket, "getaddrinfo", failing)

        with pytest.raises(WebhookHostUnresolvable, match="could not be resolved"):
            webhook_host_gateway.resolve(WebhookTarget("nowhere.example", 443))

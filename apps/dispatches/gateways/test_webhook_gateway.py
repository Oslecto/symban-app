"""Against a real HTTP(S) server on localhost: cheap, local and deterministic,
so nothing is mocked here. The URLs name a host that does not resolve; the
gateway is handed 127.0.0.1 to connect to, as resolve_webhook_address does."""

import shutil
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from apps.dispatches.domain.outcomes import HttpResponse, NoResponse
from apps.dispatches.gateways import webhook_gateway

received: list[tuple[str, dict[str, str], bytes]] = []


class _Receiver(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        received.append((self.path, dict(self.headers), body))
        if self.path == "/slow":
            time.sleep(1)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
        else:
            self.send_response({"/ok": 202, "/gone": 410, "/down": 503}.get(self.path, 200))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: object) -> None:
        return None


LOOPBACK = "127.0.0.1"
# Reserved for documentation (RFC 6761): never resolves, so a request that
# reaches the test server can only have gone to the pinned address.
HOST = "agent.invalid"


def _serve(httpd: ThreadingHTTPServer) -> Iterator[int]:
    received.clear()
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def server() -> Iterator[str]:
    yield from (
        f"http://{HOST}:{port}" for port in _serve(ThreadingHTTPServer((LOOPBACK, 0), _Receiver))
    )


@pytest.fixture
def refused_port() -> Iterator[int]:
    """A port on LOOPBACK that refuses connections for the whole test (K355).

    It is the local port of a connected client socket, held until the test
    ends: the OS does not hand it to any other port-0 bind meanwhile (every
    test server here binds port 0, on any xdist worker), and nothing listens
    on it, so a new connection is refused at once. A guessed port (port + 1)
    or a port freed before use can go to another test's server; a socket that
    is only bound is not enough either, since macOS drops the connection
    attempt (a timeout, not a refusal)."""
    with (
        socket.create_server((LOOPBACK, 0)) as listener,
        socket.create_connection(listener.getsockname()) as client,
        listener.accept()[0],
    ):
        yield client.getsockname()[1]


@pytest.fixture
def certificate(tmp_path: Path) -> tuple[Path, Path]:
    """A self-signed certificate for HOST (key, cert), made with the openssl
    CLI: no Python dependency is needed for one test certificate."""
    if shutil.which("openssl") is None:
        pytest.skip("openssl CLI not available")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            f"/CN={HOST}",
            "-addext",
            f"subjectAltName=DNS:{HOST}",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return key, cert


@pytest.fixture
def tls_server(certificate: tuple[Path, Path]) -> Iterator[tuple[str, list[str | None]]]:
    """An HTTPS receiver that records the TLS SNI name of each handshake."""
    key, cert = certificate
    server_names: list[str | None] = []
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    context.sni_callback = lambda _sock, name, _ctx: server_names.append(name)
    httpd = ThreadingHTTPServer((LOOPBACK, 0), _Receiver)
    httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    for port in _serve(httpd):
        yield f"https://{HOST}:{port}", server_names


@pytest.fixture
def trust(monkeypatch: pytest.MonkeyPatch, certificate: tuple[Path, Path]) -> None:
    """Make the gateway trust the test certificate, and nothing else."""
    context = ssl.create_default_context(cafile=str(certificate[1]))
    monkeypatch.setattr(webhook_gateway, "tls_context", lambda: context)


@pytest.mark.integration
class TestPost:
    def test_connects_to_the_given_address_and_names_the_urls_host(self, server: str) -> None:
        result = webhook_gateway.post(
            server + "/ok", LOOPBACK, b'{"a":1}', {"X-Symban-Event": "test"}
        )

        assert result == HttpResponse(202)
        ((path, headers, body),) = received
        assert (path, body, headers["X-Symban-Event"]) == ("/ok", b'{"a":1}', "test")
        assert headers["Host"] == server.removeprefix("http://")

    def test_sends_an_authorization_header_as_given(self, server: str) -> None:
        # A made-up receiver credential (#118); urllib must not drop or
        # rewrite it.
        bearer = "Bearer grok-abc.DEF_123"  # pragma: allowlist secret

        webhook_gateway.post(server + "/ok", LOOPBACK, b"{}", {"Authorization": bearer})

        ((_, headers, _),) = received
        assert headers["Authorization"] == bearer

    def test_ignores_proxy_settings_that_would_resolve_the_host_again(
        self, server: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")

        assert webhook_gateway.post(server + "/ok", LOOPBACK, b"{}", {}) == HttpResponse(202)

    def test_https_sends_the_urls_host_as_sni_and_checks_the_certificate_against_it(
        self, tls_server: tuple[str, list[str | None]], trust: None
    ) -> None:
        url, server_names = tls_server

        result = webhook_gateway.post(url + "/ok", LOOPBACK, b"{}", {})

        assert result == HttpResponse(202)
        assert server_names == [HOST]
        ((_, headers, _),) = received
        assert headers["Host"] == url.removeprefix("https://")

    def test_https_refuses_a_certificate_for_another_name(
        self, tls_server: tuple[str, list[str | None]], trust: None
    ) -> None:
        url, _ = tls_server
        other_name = url.replace(HOST, "localhost")  # Same server and cert, other name.

        result = webhook_gateway.post(other_name + "/ok", LOOPBACK, b"{}", {})

        assert isinstance(result, NoResponse)
        assert "certificate" in result.error.lower()
        assert received == []

    def test_https_refuses_an_untrusted_certificate(
        self, tls_server: tuple[str, list[str | None]]
    ) -> None:
        url, _ = tls_server

        result = webhook_gateway.post(url + "/ok", LOOPBACK, b"{}", {})

        assert isinstance(result, NoResponse)
        assert "certificate verify failed" in result.error.lower()
        assert received == []

    @pytest.mark.parametrize(("path", "code"), [("/gone", 410), ("/down", 503)])
    def test_returns_error_statuses_instead_of_raising(
        self, server: str, path: str, code: int
    ) -> None:
        assert webhook_gateway.post(server + path, LOOPBACK, b"{}", {}) == HttpResponse(code)

    def test_does_not_follow_redirects(self, server: str) -> None:
        assert webhook_gateway.post(server + "/redirect", LOOPBACK, b"{}", {}) == HttpResponse(302)
        assert [path for path, _, _ in received] == ["/redirect"]

    def test_a_refused_connection_is_no_response(self, refused_port: int) -> None:
        result = webhook_gateway.post(
            f"http://{HOST}:{refused_port}/?token=abc", LOOPBACK, b"{}", {}
        )

        assert isinstance(result, NoResponse)
        assert result.error.startswith("No response:")
        assert "token=abc" not in result.error

    def test_a_slow_agent_times_out(self, server: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(webhook_gateway, "TIMEOUT_SECONDS", 0.2)

        assert webhook_gateway.post(server + "/slow", LOOPBACK, b"{}", {}) == NoResponse(
            "Timed out"
        )

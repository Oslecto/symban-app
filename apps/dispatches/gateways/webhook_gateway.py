"""Outbound HTTP to an agent's webhook. Standard library only: one POST with
a timeout needs no client dependency (CLAUDE.md, "Dependencies").

The POST goes to an address the caller already checked
(resolve_webhook_address), never to whatever the URL's name resolves to at
connect time: resolving again would let DNS point the request at our own
network between the check and the connection (SSRF, DNS rebinding). The
Host header, TLS SNI and the certificate check still use the URL's name.
Proxies from the environment are ignored for the same reason: a proxy would
resolve the name itself.

Translates every transport failure into NoResponse and every HTTP status,
error statuses included, into HttpResponse; the domain decides what each
means. Errors never quote the URL: its query string may hold a token.
"""

import socket
import ssl
import urllib.error
import urllib.request
from functools import partial
from http.client import HTTPConnection, HTTPException, HTTPResponse, HTTPSConnection
from typing import Any
from urllib.request import Request

from apps.dispatches.domain.outcomes import HttpResponse, NoResponse

TIMEOUT_SECONDS = 10


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the signed body somewhere the person never
    configured, so it surfaces as its 3xx status instead."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class _PinnedHTTPConnection(HTTPConnection):
    """Opens the TCP socket to `address` instead of resolving `self.host`;
    everything else (Host header included) still uses `self.host`."""

    address = ""

    def connect(self) -> None:
        self.sock = socket.create_connection((self.address, self.port), self.timeout)


class _PinnedHTTPSConnection(HTTPSConnection, _PinnedHTTPConnection):
    """HTTPSConnection.connect opens the socket with super().connect(), which
    this base order resolves to the pinned connect above, then wraps it in
    TLS with server_hostname=self.host: SNI and the certificate check use
    the URL's name, not the address."""


class _PinnedHandler(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    """Serves http and https, both pinned to one checked address. Being both
    handler types, it replaces urllib's defaults in build_opener."""

    def __init__(self, address: str) -> None:
        super().__init__()
        self._address = address
        self._tls = tls_context()

    def _connection(
        self, connection_class: type[_PinnedHTTPConnection], host: str, **kwargs: Any
    ) -> HTTPConnection:
        # Any: urllib's do_open passes its own connection arguments (timeout,
        # context) through, untyped; they go to the constructor unchanged.
        connection = connection_class(host, **kwargs)
        connection.address = self._address
        return connection

    def http_open(self, req: Request) -> HTTPResponse:
        return self.do_open(partial(self._connection, _PinnedHTTPConnection), req)

    def https_open(self, req: Request) -> HTTPResponse:
        return self.do_open(
            partial(self._connection, _PinnedHTTPSConnection), req, context=self._tls
        )


def tls_context() -> ssl.SSLContext:
    """Certificates verified against the system's CAs, hostname checked."""
    return ssl.create_default_context()


def _describe(exc: Exception) -> str:
    if isinstance(exc, TimeoutError | socket.timeout):
        return "Timed out"
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    if isinstance(reason, TimeoutError | socket.timeout):
        return "Timed out"
    return f"No response: {reason}"[:200]


def post(url: str, address: str, body: bytes, headers: dict[str, str]) -> HttpResponse | NoResponse:
    """POST `body` to `url`, connecting to `address` (an IP the caller
    checked for that URL's host)."""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirects, _PinnedHandler(address)
    )
    request = Request(url, data=body, headers=headers, method="POST")
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return HttpResponse(response.status)
    except urllib.error.HTTPError as exc:
        return HttpResponse(exc.code)
    except (OSError, HTTPException) as exc:
        return NoResponse(_describe(exc))

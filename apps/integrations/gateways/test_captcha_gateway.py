"""captcha_gateway against a real HTTP server on this machine standing in
for Cloudflare's siteverify: the request it sends and how it reads each
answer, with no mock of urllib."""

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest
from django.test import override_settings

from apps.integrations.domain.exceptions import SpamCheckFailed, SpamCheckUnavailable
from apps.integrations.gateways import captcha_gateway

SECRET = "0x4AAAAAAAreal-looking-secret"  # pragma: allowlist secret
GOOD = {"success": True, "hostname": "symban.app", "action": "public-form"}


@dataclass
class FakeSiteverify:
    status: int = 200
    body: bytes = json.dumps(GOOD).encode()
    delay: float = 0.0
    received: list[dict[str, list[str]]] = field(default_factory=list)

    def answer(self, answer: object, status: int = 200) -> None:
        self.body = json.dumps(answer).encode() if not isinstance(answer, bytes) else answer
        self.status = status


@pytest.fixture
def siteverify(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSiteverify]:
    fake = FakeSiteverify()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers["Content-Length"])
            fake.received.append(parse_qs(self.rfile.read(length).decode()))
            time.sleep(fake.delay)
            self.send_response(fake.status)
            self.send_header("Content-Type", "application/json")
            if 300 <= fake.status < 400:
                self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.end_headers()
            self.wfile.write(fake.body)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    monkeypatch.setattr(
        captcha_gateway, "VERIFY_URL", f"http://127.0.0.1:{server.server_port}/siteverify"
    )
    with override_settings(TURNSTILE_SECRET_KEY=SECRET):
        yield fake
    server.shutdown()
    server.server_close()


@pytest.mark.integration
class TestVerify:
    def test_passes_when_cloudflare_vouches_for_this_site_and_action(
        self, siteverify: FakeSiteverify
    ) -> None:
        captcha_gateway.verify("token-1", "203.0.113.7", "symban.app")

        assert siteverify.received == [
            {"secret": [SECRET], "response": ["token-1"], "remoteip": ["203.0.113.7"]}
        ]

    @pytest.mark.parametrize(
        "answer",
        [
            {"success": False, "error-codes": ["invalid-input-response"]},
            {"success": "true", "hostname": "symban.app", "action": "public-form"},
            {**GOOD, "hostname": "evil.example"},
            {**GOOD, "action": "login"},
            {"success": True},
        ],
    )
    def test_fails_when_cloudflare_does_not_vouch_for_it(
        self, siteverify: FakeSiteverify, answer: dict[str, object]
    ) -> None:
        siteverify.answer(answer)

        with pytest.raises(SpamCheckFailed):
            captcha_gateway.verify("token-1", "203.0.113.7", "symban.app")

    def test_another_form_names_its_own_action(self, siteverify: FakeSiteverify) -> None:
        # The sign-up page (K166.1) has its own widget action: a token made
        # for the public form is refused there, and the other way round.
        siteverify.answer({**GOOD, "action": "signup"})

        captcha_gateway.verify("token-1", "203.0.113.7", "symban.app", action="signup")
        with pytest.raises(SpamCheckFailed):
            captcha_gateway.verify("token-1", "203.0.113.7", "symban.app")

    @pytest.mark.parametrize("token", ["", "x" * 2049])
    def test_a_missing_or_oversized_token_fails_without_asking(
        self, siteverify: FakeSiteverify, token: str
    ) -> None:
        with pytest.raises(SpamCheckFailed):
            captcha_gateway.verify(token, "203.0.113.7", "symban.app")

        assert siteverify.received == []

    def test_a_test_secret_reads_only_success(self, siteverify: FakeSiteverify) -> None:
        siteverify.answer({"success": True, "hostname": "example.com"})

        with override_settings(
            TURNSTILE_SECRET_KEY="1x0000000000000000000000000000000AA"  # pragma: allowlist secret
        ):
            captcha_gateway.verify("token-1", "127.0.0.1", "localhost")

    @pytest.mark.parametrize(
        ("status", "body"), [(500, b"{}"), (302, b"{}"), (200, b"<html>"), (200, b"[true]")]
    )
    def test_an_answer_it_cannot_read_fails_closed(
        self, siteverify: FakeSiteverify, status: int, body: bytes
    ) -> None:
        siteverify.answer(body, status=status)

        with pytest.raises(SpamCheckUnavailable):
            captcha_gateway.verify("token-1", "203.0.113.7", "symban.app")

    def test_no_answer_in_time_fails_closed(
        self, siteverify: FakeSiteverify, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(captcha_gateway, "TIMEOUT_SECONDS", 0.2)
        siteverify.delay = 1.0

        with pytest.raises(SpamCheckUnavailable):
            captcha_gateway.verify("token-1", "203.0.113.7", "symban.app")

    def test_nothing_listening_fails_closed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(captcha_gateway, "VERIFY_URL", "http://127.0.0.1:1/siteverify")

        with pytest.raises(SpamCheckUnavailable):
            captcha_gateway.verify("token-1", "203.0.113.7", "symban.app")

    def test_never_logs_the_token_the_secret_or_the_ip(
        self, siteverify: FakeSiteverify, caplog: pytest.LogCaptureFixture
    ) -> None:
        siteverify.answer(b"{}", status=500)

        with pytest.raises(SpamCheckUnavailable):
            captcha_gateway.verify("token-1", "203.0.113.7", "symban.app")

        assert caplog.records
        for text in ("token-1", SECRET, "203.0.113.7"):
            assert text not in caplog.text

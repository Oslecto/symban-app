"""The Resend backend against a real HTTP server on localhost (the
`fake_resend` fixture): only Resend itself is replaced."""

import logging
import traceback
import urllib.error
import urllib.request
from typing import Any

import pytest
from django.core.mail import EmailMessage, EmailMultiAlternatives

from apps.accounts._resend_helpers import API_KEY, FakeResend, Reply
from apps.accounts.gateways import resend_backend
from apps.accounts.gateways.resend_backend import IDEMPOTENCY_HEADER, ResendError

LINK = "https://symban.app/password-reset/MQ/token-k127/"
KEY = "password-reset/7"


def a_message(*, key: str | None = KEY) -> EmailMultiAlternatives:
    message = EmailMultiAlternatives(
        subject="Reset your Symban password",
        body=f"Open {LINK}",
        from_email="Symban <no-reply@symban.app>",
        to=["ana@example.com"],
        headers={IDEMPOTENCY_HEADER: key} if key else None,
    )
    message.attach_alternative(f'<a href="{LINK}">Set a new password</a>', "text/html")
    return message


def send(message: EmailMessage) -> int:
    return message.send(using="default")


def failure(fake: FakeResend, reply: Reply) -> ResendError:
    fake.replies.append(reply)
    with pytest.raises(ResendError) as caught:
        send(a_message())
    return caught.value


@pytest.mark.integration
class TestAccepted:
    def test_posts_the_email_as_json_with_the_key_and_the_idempotency_key(
        self, fake_resend: FakeResend
    ) -> None:
        assert send(a_message()) == 1

        [request] = fake_resend.requests
        assert request.path == "/emails"
        assert request.headers["Authorization"] == f"Bearer {API_KEY}"
        assert request.headers["Content-Type"] == "application/json"
        # Cloudflare in front of Resend refuses urllib's default
        # (Python-urllib/3.x) with error 1010. The product's own identity
        # passes; a browser User-Agent would impersonate one.
        assert request.headers["User-Agent"] == "Symban/1.0 (+https://symban.app)"
        assert "Mozilla" not in request.headers["User-Agent"]
        assert request.headers["Idempotency-Key"] == KEY
        assert request.body == {
            "from": "Symban <no-reply@symban.app>",
            "to": ["ana@example.com"],
            "subject": "Reset your Symban password",
            "text": f"Open {LINK}",
            "html": f'<a href="{LINK}">Set a new password</a>',
        }

    def test_without_a_key_sends_no_idempotency_key(self, fake_resend: FakeResend) -> None:
        send(a_message(key=None))

        [request] = fake_resend.requests
        assert "Idempotency-Key" not in request.headers

    def test_a_plain_text_email_has_no_html(self, fake_resend: FakeResend) -> None:
        EmailMessage("Hi", "Plain", "no-reply@symban.app", ["ana@example.com"]).send(
            using="default"
        )

        [request] = fake_resend.requests
        assert "html" not in request.body
        assert request.body["text"] == "Plain"

    def test_counts_every_message_sent(self, fake_resend: FakeResend) -> None:
        backend = resend_backend.EmailBackend(api_key=API_KEY, timeout=0.5)

        sent = backend.send_messages([a_message(key="a"), a_message(key="b")])

        assert (sent, len(fake_resend.accepted)) == (2, 2)

    def test_logs_the_resend_id_and_nothing_secret(
        self, fake_resend: FakeResend, caplog: pytest.LogCaptureFixture
    ) -> None:
        fake_resend.replies.append(Reply(200, {"id": "4ef9a417"}))

        with caplog.at_level(logging.DEBUG):
            send(a_message())

        assert "4ef9a417" in caplog.text
        for secret in (API_KEY, LINK, KEY, "ana@example.com"):
            assert secret not in caplog.text


@pytest.mark.integration
class TestAlreadySent:
    def test_a_reused_key_after_an_accepted_send_counts_as_sent(
        self, fake_resend: FakeResend
    ) -> None:
        # Resend answers 409 invalid_idempotent_request only for a key whose
        # email it already accepted (with a different payload): sent, once.
        send(a_message())

        assert send(a_message()) == 1
        assert (len(fake_resend.requests), len(fake_resend.accepted)) == (2, 1)


@pytest.mark.integration
class TestTransientFailures:
    def test_a_timeout(self, fake_resend: FakeResend) -> None:
        error = failure(fake_resend, Reply(delay=1.0))

        assert (error.status, error.name, error.transient) == (None, "timeout", True)

    def test_a_refused_connection(
        self, fake_resend: FakeResend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Port 1: nothing listens there.
        monkeypatch.setattr(resend_backend, "API_URL", "http://127.0.0.1:1/emails")

        with pytest.raises(ResendError) as caught:
            send(a_message())

        assert (caught.value.status, caught.value.name, caught.value.transient) == (
            None,
            "unreachable",
            True,
        )

    @pytest.mark.parametrize(
        ("status", "name"),
        [
            (500, "internal_server_error"),
            (503, "application_error"),
            (429, "rate_limit_exceeded"),
            (409, "concurrent_idempotent_requests"),
        ],
    )
    def test_statuses_worth_retrying(self, fake_resend: FakeResend, status: int, name: str) -> None:
        error = failure(fake_resend, Reply(status, {"name": name, "message": "x"}))

        assert (error.status, error.name, error.transient) == (status, name, True)


@pytest.mark.integration
class TestRejections:
    @pytest.mark.parametrize(
        ("status", "name"),
        [
            (400, "validation_error"),
            (401, "missing_api_key"),
            (403, "invalid_api_key"),
            (404, "not_found"),
            (422, "invalid_from_address"),
            (409, "some_other_conflict"),
        ],
    )
    def test_statuses_not_worth_retrying(
        self, fake_resend: FakeResend, status: int, name: str
    ) -> None:
        error = failure(fake_resend, Reply(status, {"name": name, "message": "x"}))

        assert (error.status, error.name, error.transient) == (status, name, False)

    def test_a_redirect_is_not_followed(self, fake_resend: FakeResend) -> None:
        # Following it would carry the API key somewhere else.
        error = failure(fake_resend, Reply(302, ""))

        assert (error.status, error.transient) == (302, False)
        assert len(fake_resend.requests) == 1

    def test_an_error_body_that_is_not_json_has_no_name(self, fake_resend: FakeResend) -> None:
        error = failure(fake_resend, Reply(400, "<html>Bad Request</html>"))

        assert (error.status, error.name, error.transient) == (400, "", False)

    def test_the_error_never_quotes_the_key_the_link_or_resends_message(
        self, fake_resend: FakeResend, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Resend's message can echo the recipient back.
        with caplog.at_level(logging.DEBUG):
            error = failure(
                fake_resend,
                Reply(422, {"name": "validation_error", "message": "Bad to: ana@example.com"}),
            )

        assert str(error) == "Resend answered 422 json validation_error"
        for secret in (API_KEY, LINK, KEY, "ana@example.com"):
            assert secret not in str(error)
            assert secret not in caplog.text


REQUEST_ID = "11111111-1111-4111-8111-111111111111"
SECRETS = (API_KEY, LINK, KEY, "ana@example.com", "token-k127")


def rendered(error: BaseException) -> str:
    return "".join(traceback.format_exception(error))


@pytest.mark.integration
class TestFailureDiagnostics:
    """A refusal keeps only status, json/non-json, a bounded category and a
    bounded request id. The page, the reason phrase and every other header
    stay out of the exception, including its cause chain."""

    def test_a_json_403_keeps_the_provider_category_and_request_id(
        self, fake_resend: FakeResend, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Resend uses validation_error for an unverified domain and
        # restricted_api_key for a key that cannot send. The message is
        # where the recipient is echoed; it is not a diagnostic.
        with caplog.at_level(logging.DEBUG):
            error = failure(
                fake_resend,
                Reply(
                    403,
                    {
                        "name": "validation_error",
                        "statusCode": 403,
                        "message": "The example.com domain is not verified. Bad to: ana@example.com",
                    },
                    reason="Forbidden ana@example.com",
                    headers={
                        "x-request-id": REQUEST_ID,
                        "x-debug": "ana@example.com token-k127",
                        "set-cookie": f"session={API_KEY}",
                    },
                ),
            )

        assert (error.status, error.name, error.transient) == (403, "validation_error", False)
        assert (error.body_kind, error.request_id) == ("json", REQUEST_ID)
        assert str(error) == f"Resend answered 403 json validation_error request_id={REQUEST_ID}"
        assert str(error) in caplog.text
        assert error.__cause__ is None
        assert error.__context__ is None
        for secret in (*SECRETS, "example.com", "Forbidden"):
            assert secret not in str(error)
            assert secret not in rendered(error)
            assert secret not in caplog.text

    def test_a_json_403_whose_name_is_not_a_category_keeps_no_name(
        self, fake_resend: FakeResend
    ) -> None:
        # A number 1010, or a sentence, is not a provider category. Copying
        # it would look like we had diagnosed error 1010.
        error = failure(
            fake_resend,
            Reply(403, {"name": 1010, "message": "error code: 1010 ana@example.com"}),
        )

        assert (error.status, error.name, error.transient) == (403, "", False)
        assert str(error) == "Resend answered 403 json"
        assert "1010" not in rendered(error)
        assert "ana@example.com" not in rendered(error)

    def test_cloudflares_1010_page_is_named_and_nothing_else_is_kept(
        self, fake_resend: FakeResend, caplog: pytest.LogCaptureFixture
    ) -> None:
        # What production got: Cloudflare, not Resend's API, refused the
        # request's signature. Plain-text body, `server: cloudflare`.
        with caplog.at_level(logging.DEBUG):
            error = failure(
                fake_resend,
                Reply(
                    403,
                    "error code: 1010 ana@example.com token-k127",
                    reason="Forbidden ana@example.com",
                    headers={
                        "Server": "cloudflare",
                        "cf-ray": "8f3a1111aaaa1111-GRU",
                        "content-type": "text/plain",
                    },
                ),
            )

        assert (error.status, error.name, error.transient) == (403, "cloudflare_1010", False)
        assert error.body_kind == "non_json"
        assert str(error) == "Resend answered 403 non_json cloudflare_1010"
        assert str(error) in caplog.text
        assert error.__cause__ is None
        assert error.__context__ is None
        for secret in (*SECRETS, "8f3a1111aaaa1111-GRU", "Forbidden"):
            assert secret not in rendered(error)
            assert secret not in caplog.text

    def test_a_1010_page_not_served_by_cloudflare_is_not_named(
        self, fake_resend: FakeResend
    ) -> None:
        error = failure(
            fake_resend,
            Reply(403, "error code: 1010", headers={"Server": "nginx"}),
        )

        assert (error.status, error.name) == (403, "")
        assert str(error) == "Resend answered 403 non_json"

    def test_another_cloudflare_page_is_not_named_1010(self, fake_resend: FakeResend) -> None:
        error = failure(
            fake_resend,
            Reply(403, "error code: 1020", headers={"Server": "cloudflare"}),
        )

        assert (error.status, error.name) == (403, "")
        assert str(error) == "Resend answered 403 non_json"

    def test_a_non_json_403_without_cloudflare_is_not_called_1010(
        self, fake_resend: FakeResend
    ) -> None:
        error = failure(
            fake_resend,
            Reply(
                403,
                "<html>Access denied. error code: 1010. ana@example.com token-k127</html>",
                reason="error code 1010",
                headers={"cf-ray": "8f3a1111aaaa1111-GRU", "content-type": "text/html"},
            ),
        )

        assert (error.status, error.name, error.transient) == (403, "", False)
        assert str(error) == "Resend answered 403 non_json"
        assert error.__cause__ is None
        assert error.__context__ is None
        text = rendered(error)
        for secret in (*SECRETS, "1010", "8f3a1111aaaa1111-GRU", "Access denied"):
            assert secret not in text

    def test_a_request_id_that_is_not_a_bounded_token_is_dropped(
        self, fake_resend: FakeResend
    ) -> None:
        error = failure(
            fake_resend,
            Reply(
                403,
                {"name": "restricted_api_key", "message": "API key is not active"},
                headers={"x-request-id": "ana@example.com token-k127"},
            ),
        )

        assert error.name == "restricted_api_key"
        assert str(error) == "Resend answered 403 json restricted_api_key"
        assert "request_id=" not in str(error)
        assert "ana@example.com" not in rendered(error)

    @pytest.mark.parametrize(
        ("body", "kind"),
        [
            ("<html>error code: 1010 ana@example.com</html>", "non_json"),
            ({"ok": True}, "json"),
            ({"id": ""}, "json"),
            ({"id": "ana@example.com"}, "json"),
            (["email-1"], "json"),
        ],
    )
    def test_a_malformed_200_is_not_accepted(
        self,
        fake_resend: FakeResend,
        caplog: pytest.LogCaptureFixture,
        body: dict[str, Any] | list[Any] | str,
        kind: str,
    ) -> None:
        fake_resend.replies.append(Reply(200, body))

        with caplog.at_level(logging.DEBUG), pytest.raises(ResendError) as caught:
            send(a_message())

        error = caught.value
        assert (error.status, error.name, error.transient) == (200, "malformed_response", True)
        assert error.body_kind == kind
        assert str(error) == f"Resend answered 200 {kind} malformed_response"
        assert str(error) in caplog.text
        assert error.__cause__ is None
        for secret in (*SECRETS, "1010"):
            assert secret not in rendered(error)
            assert secret not in caplog.text

    def test_a_timeout_does_not_chain_the_socket_error(self, fake_resend: FakeResend) -> None:
        error = failure(fake_resend, Reply(delay=1.0))

        assert (error.status, error.name, error.transient) == (None, "timeout", True)
        assert str(error) == "Resend could not be reached: timeout"
        assert error.__cause__ is None
        assert error.__context__ is None

    def test_a_network_error_does_not_keep_its_reason(
        self, fake_resend: FakeResend, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Opener:
            def open(self, *args: object, **kwargs: object) -> object:
                raise urllib.error.URLError("ana@example.com token-k127 " + API_KEY)

        monkeypatch.setattr(urllib.request, "build_opener", lambda *args, **kwargs: Opener())

        with pytest.raises(ResendError) as caught:
            send(a_message())

        error = caught.value
        assert (error.status, error.name, error.transient) == (None, "unreachable", True)
        assert str(error) == "Resend could not be reached: unreachable"
        assert error.__cause__ is None
        assert error.__context__ is None
        for secret in SECRETS:
            assert secret not in rendered(error)

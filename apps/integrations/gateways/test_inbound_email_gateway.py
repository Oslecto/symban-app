from collections.abc import Callable, Iterator
from typing import Any

import pytest

from apps.integrations._resend_inbound_helpers import Answer, FakeInbound, serving
from apps.integrations.domain.email_content import AttachmentLink
from apps.integrations.domain.exceptions import EmailUnreadable, InvalidInboundEmail
from apps.integrations.gateways import inbound_email_gateway

SECRET = "whsec_c2VjcmV0"  # pragma: allowlist secret


# Any: pytest-django's `settings` fixture (a SettingsWrapper it does not export).
@pytest.mark.unit
class TestInboundEmailSettings:
    def test_on_with_both_variables(self, settings: Any) -> None:
        settings.RESEND_INBOUND_API_KEY = "re_key"  # pragma: allowlist secret
        settings.RESEND_INBOUND_WEBHOOK_SECRET = SECRET

        assert inbound_email_gateway.is_configured() is True
        assert inbound_email_gateway.webhook_secret() == SECRET

    @pytest.mark.parametrize(("api_key", "secret"), [("", SECRET), ("re_key", ""), ("", "")])
    def test_off_without_either(self, settings: Any, api_key: str, secret: str) -> None:
        settings.RESEND_INBOUND_API_KEY = api_key
        settings.RESEND_INBOUND_WEBHOOK_SECRET = secret

        assert inbound_email_gateway.is_configured() is False


EMAIL_ID = "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"
EMAIL_PATH = f"/emails/receiving/{EMAIL_ID}"
LINKS_PATH = f"{EMAIL_PATH}/attachments?limit=100"
API_KEY = "re_inbound_k1362"  # pragma: allowlist secret


@pytest.fixture
def fake_inbound(settings: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeInbound]:
    """The gateway pointed at a local Receiving API with a short timeout:
    nothing leaves the machine."""
    with serving() as fake:
        monkeypatch.setattr(inbound_email_gateway, "API_URL", fake.url)
        monkeypatch.setattr(inbound_email_gateway, "TIMEOUT_SECONDS", 0.5)
        settings.RESEND_INBOUND_API_KEY = API_KEY
        yield fake


def _unreadable(call: Callable[[], object]) -> EmailUnreadable:
    with pytest.raises(EmailUnreadable) as caught:
        call()
    return caught.value


@pytest.mark.integration
class TestGetEmail:
    def test_reads_the_email_with_the_key_and_the_product_user_agent(
        self, fake_inbound: FakeInbound
    ) -> None:
        fake_inbound.answers[EMAIL_PATH] = Answer(
            body={"from": "ana@example.com", "subject": "Disk full", "text": "98%"}
        )

        email = inbound_email_gateway.get_email(EMAIL_ID)

        assert (email.sender, email.subject, email.text) == ("ana@example.com", "Disk full", "98%")
        [asked] = fake_inbound.asked
        assert asked.path == EMAIL_PATH
        assert asked.headers["Authorization"] == f"Bearer {API_KEY}"
        assert asked.headers["User-Agent"] == "Symban/1.0 (+https://symban.app)"

    @pytest.mark.parametrize(
        ("answer", "message", "transient"),
        [
            (
                Answer(404, {"name": "not_found", "message": "ana@x"}),
                "Resend answered 404 not_found.",
                False,
            ),
            (Answer(401, "<html>no</html>"), "Resend answered 401.", False),
            (
                Answer(429, {"name": "rate_limit_exceeded"}),
                "Resend answered 429 rate_limit_exceeded.",
                True,
            ),
            (Answer(503, {"name": "Down for maintenance"}), "Resend answered 503.", True),
            (Answer(302, location="https://elsewhere.example.com/"), "Resend answered 302.", False),
            (Answer(delay=2), "Resend could not be reached: timeout.", True),
        ],
    )
    def test_a_failure_keeps_only_the_status_and_a_category(
        self, fake_inbound: FakeInbound, answer: Answer, message: str, transient: bool
    ) -> None:
        fake_inbound.answers[EMAIL_PATH] = answer

        failure = _unreadable(lambda: inbound_email_gateway.get_email(EMAIL_ID))

        assert (str(failure), failure.transient) == (message, transient)
        assert failure.__cause__ is None and failure.__context__ is None

    def test_an_unreachable_api_is_transient(
        self, settings: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings.RESEND_INBOUND_API_KEY = API_KEY
        monkeypatch.setattr(inbound_email_gateway, "API_URL", "http://127.0.0.1:9")

        failure = _unreadable(lambda: inbound_email_gateway.get_email(EMAIL_ID))

        assert (str(failure), failure.transient) == (
            "Resend could not be reached: unreachable.",
            True,
        )

    def test_an_answer_that_is_not_json_is_invalid(self, fake_inbound: FakeInbound) -> None:
        fake_inbound.answers[EMAIL_PATH] = Answer(body=b"not json")

        with pytest.raises(InvalidInboundEmail):
            inbound_email_gateway.get_email(EMAIL_ID)

    def test_an_answer_too_large_is_refused(
        self, fake_inbound: FakeInbound, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(inbound_email_gateway, "MAX_EMAIL_BYTES", 10)
        fake_inbound.answers[EMAIL_PATH] = Answer(body={"from": "ana@example.com"})

        failure = _unreadable(lambda: inbound_email_gateway.get_email(EMAIL_ID))

        assert (str(failure), failure.transient) == ("Resend answered 200 too_large.", False)

    def test_an_id_that_could_change_the_path_is_never_sent(
        self, fake_inbound: FakeInbound
    ) -> None:
        with pytest.raises(InvalidInboundEmail):
            inbound_email_gateway.get_email("../emails")

        assert fake_inbound.asked == []


@pytest.mark.integration
class TestAttachments:
    def test_lists_the_download_links(self, fake_inbound: FakeInbound) -> None:
        fake_inbound.answers[LINKS_PATH] = Answer(
            body={
                "object": "list",
                "data": [{"id": "a1", "download_url": "https://x.resend.com/a1"}],
            }
        )

        assert inbound_email_gateway.list_attachment_links(EMAIL_ID) == (
            AttachmentLink("a1", "https://x.resend.com/a1"),
        )

    def test_downloads_without_the_api_key(self, fake_inbound: FakeInbound) -> None:
        fake_inbound.answers["/file?Signature=s"] = Answer(body=b"%PDF-1.4 body")

        content = inbound_email_gateway.download(
            f"{fake_inbound.url}/file?Signature=s", max_bytes=100
        )

        assert content == b"%PDF-1.4 body"
        [asked] = fake_inbound.asked
        assert "Authorization" not in asked.headers
        assert asked.headers["User-Agent"] == "Symban/1.0 (+https://symban.app)"

    def test_a_file_over_the_limit_is_none(self, fake_inbound: FakeInbound) -> None:
        fake_inbound.answers["/big"] = Answer(body=b"x" * 11)

        assert inbound_email_gateway.download(f"{fake_inbound.url}/big", max_bytes=10) is None
        assert inbound_email_gateway.download(f"{fake_inbound.url}/big", max_bytes=11) == b"x" * 11

    def test_an_expired_link_is_a_permanent_failure(self, fake_inbound: FakeInbound) -> None:
        fake_inbound.answers["/gone"] = Answer(403, b"AccessDenied")

        failure = _unreadable(
            lambda: inbound_email_gateway.download(f"{fake_inbound.url}/gone", max_bytes=10)
        )

        assert (str(failure), failure.transient) == ("Resend answered 403.", False)

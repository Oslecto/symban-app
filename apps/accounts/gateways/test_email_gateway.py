from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.core.mail import EmailMultiAlternatives

from apps.accounts._resend_helpers import FakeResend, Reply
from apps.accounts.domain.emails import OutgoingEmail
from apps.accounts.domain.exceptions import EmailNotConfigured, EmailNotSent, EmailRejected
from apps.accounts.gateways import email_gateway

EMAIL = OutgoingEmail(
    to="ana@example.com",
    subject="Reset your Symban password",
    text="Open https://symban.app/reset/x/",
    html='<a href="https://symban.app/reset/x/">Set a new password</a>',
)
KEY = "password-reset/7"


@pytest.fixture
def configured(settings: Any) -> None:
    settings.PUBLIC_BASE_URL = "https://symban.app"
    settings.DEFAULT_FROM_EMAIL = "Symban <no-reply@symban.app>"


@pytest.mark.integration
class TestIsConfigured:
    def test_true_with_a_mailer_and_a_public_base_url(self, configured: None) -> None:
        assert email_gateway.is_configured() is True

    def test_false_without_a_mailer(self, configured: None, settings: Any) -> None:
        settings.MAILERS = {}

        assert email_gateway.is_configured() is False

    def test_false_without_a_public_base_url(self, configured: None, settings: Any) -> None:
        # Every email this app sends links back to it; a link built from the
        # request's Host could be poisoned, so no base URL means no email.
        settings.PUBLIC_BASE_URL = ""

        assert email_gateway.is_configured() is False


@pytest.mark.integration
class TestSend:
    def test_sends_text_and_html_from_the_deployment_sender(self, configured: None) -> None:
        email_gateway.send(EMAIL, idempotency_key=KEY)

        [sent] = mail.outbox
        assert (sent.from_email, sent.to, sent.subject, sent.body) == (
            "Symban <no-reply@symban.app>",
            ["ana@example.com"],
            "Reset your Symban password",
            "Open https://symban.app/reset/x/",
        )
        assert isinstance(sent, EmailMultiAlternatives)
        assert sent.alternatives == [
            ('<a href="https://symban.app/reset/x/">Set a new password</a>', "text/html")
        ]

    def test_refuses_without_configuration(self, configured: None, settings: Any) -> None:
        settings.MAILERS = {}

        with pytest.raises(EmailNotConfigured):
            email_gateway.send(EMAIL, idempotency_key=KEY)

    def test_carries_the_idempotency_key_as_a_header(self, configured: None) -> None:
        email_gateway.send(EMAIL, idempotency_key=KEY)

        [sent] = mail.outbox
        assert sent.extra_headers == {"Resend-Idempotency-Key": KEY}

    def test_goes_to_resend_with_the_key(self, configured: None, fake_resend: FakeResend) -> None:
        email_gateway.send(EMAIL, idempotency_key=KEY)

        [request] = fake_resend.accepted
        assert request.headers["Idempotency-Key"] == KEY
        assert (request.body["from"], request.body["to"]) == (
            "Symban <no-reply@symban.app>",
            ["ana@example.com"],
        )

    def test_goes_to_resend_with_extra_headers_and_the_key_apart(
        self, configured: None, fake_resend: FakeResend
    ) -> None:
        # K322.3: the lifecycle emails' List-Unsubscribe headers go in the
        # API's `headers` field; the idempotency key stays an HTTP header.
        unsubscribe = {
            "List-Unsubscribe": "<https://symban.app/email/unsubscribe/t/>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }

        email_gateway.send(EMAIL, idempotency_key=KEY, headers=unsubscribe)

        [request] = fake_resend.accepted
        assert request.headers["Idempotency-Key"] == KEY
        assert request.body["headers"] == unsubscribe

    def test_a_transactional_email_sends_no_headers_field(
        self, configured: None, fake_resend: FakeResend
    ) -> None:
        email_gateway.send(EMAIL, idempotency_key=KEY)

        [request] = fake_resend.accepted
        assert "headers" not in request.body

    @pytest.mark.parametrize("reply", [Reply(500, {"name": "x"}), Reply(delay=1.0)])
    def test_a_transient_resend_failure_is_email_not_sent(
        self, configured: None, fake_resend: FakeResend, reply: Reply
    ) -> None:
        fake_resend.replies.append(reply)

        with pytest.raises(EmailNotSent):
            email_gateway.send(EMAIL, idempotency_key=KEY)

    def test_a_resend_refusal_is_email_rejected(
        self, configured: None, fake_resend: FakeResend
    ) -> None:
        fake_resend.replies.append(Reply(403, {"name": "invalid_api_key"}))

        with pytest.raises(EmailRejected):
            email_gateway.send(EMAIL, idempotency_key=KEY)

    def test_a_non_json_403_is_rejected_and_a_malformed_200_is_not_sent(
        self, configured: None, fake_resend: FakeResend
    ) -> None:
        fake_resend.replies.append(
            Reply(403, "<html>error code: 1010 ana@example.com</html>", reason="error code 1010")
        )

        with pytest.raises(EmailRejected) as rejected:
            email_gateway.send(EMAIL, idempotency_key=KEY)

        cause = rejected.value.__cause__
        assert cause is not None
        assert str(cause) == "Resend answered 403 non_json"
        assert cause.__cause__ is None

        fake_resend.replies.append(Reply(200, {"id": ""}))

        with pytest.raises(EmailNotSent) as not_sent:
            email_gateway.send(EMAIL, idempotency_key=KEY)

        not_sent_cause = not_sent.value.__cause__
        assert not_sent_cause is not None
        assert str(not_sent_cause) == "Resend answered 200 json malformed_response"


@pytest.mark.integration
class TestPasswordResetEmail:
    LINK = "https://symban.app/password-reset/MQ/abc-123/"

    def test_renders_subject_text_and_html_for_the_account(self) -> None:
        email = email_gateway.password_reset_email("ana@example.com", self.LINK)

        assert (email.to, email.subject) == ("ana@example.com", "Reset your Symban password")
        assert "ana@example.com" in email.text
        assert self.LINK in email.text.splitlines()
        assert f'href="{self.LINK}"' in email.html
        assert '<b style="color:#18181b;">ana@example.com</b>' in email.html

    def test_says_how_long_the_link_lasts_from_the_setting(self, settings: Any) -> None:
        settings.PASSWORD_RESET_TIMEOUT = 2 * 3600

        email = email_gateway.password_reset_email("ana@example.com", self.LINK)

        assert "expires in 2 hours" in email.text
        assert "expires in 2 hours" in email.html

    def test_escapes_the_address_in_the_html_only(self) -> None:
        odd = 'o"brien<x>@example.com'

        email = email_gateway.password_reset_email(odd, self.LINK)

        assert "o&quot;brien&lt;x&gt;@example.com" in email.html
        assert odd in email.text


@pytest.mark.integration
class TestSignupEmail:
    LINK = "https://symban.app/signup/abc-123/"

    def test_renders_the_link_and_how_long_it_lasts(self) -> None:
        email = email_gateway.signup_email("ana@example.com", self.LINK, timedelta(hours=24))

        assert (email.to, email.subject) == ("ana@example.com", "Create your Symban account")
        assert self.LINK in email.text.splitlines()
        assert f'href="{self.LINK}"' in email.html
        assert "The link works once and expires in 1 day." in email.text
        assert "The link works once and expires in 1 day." in email.html

    def test_escapes_the_address_in_the_html_only(self) -> None:
        odd = 'o"brien<x>@example.com'

        email = email_gateway.signup_email(odd, self.LINK, timedelta(hours=24))

        assert "o&quot;brien&lt;x&gt;@example.com" in email.html
        assert odd in email.text


@pytest.mark.integration
class TestSignupAccountExistsEmail:
    @pytest.fixture(autouse=True)
    def _base_url(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://symban.app"

    def test_points_to_sign_in_and_password_reset_with_no_sign_up_link(self) -> None:
        email = email_gateway.signup_account_exists_email("ana@example.com")

        assert (email.to, email.subject) == ("ana@example.com", "You already have a Symban account")
        lines = email.text.splitlines()
        assert "https://symban.app/login/" in lines
        assert "https://symban.app/password-reset/" in lines
        assert 'href="https://symban.app/login/"' in email.html
        assert 'href="https://symban.app/password-reset/"' in email.html
        assert "/signup/" not in email.text + email.html


@pytest.mark.integration
def test_the_email_draws_logo_b_without_svg() -> None:
    # K116's mark (a dot and an agent chip on the violet square), as table
    # cells: many email clients block SVG.
    html = email_gateway.password_reset_email("ana@example.com", "https://symban.app/x/").html

    assert "<svg" not in html
    assert "width:8px;height:8px;background:#ffffff;border-radius:4px;" in html
    assert "width:7px;height:8px;background:#ffffff;border-radius:2px;" in html

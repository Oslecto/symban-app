"""The public form's page, /f/<public_id>/ (K135.2): real HTTP through
Django's test client; only Cloudflare's siteverify is faked, at its
gateway (CLAUDE.md, "Mock policy")."""

import logging
import re
from collections.abc import Iterator
from typing import TYPE_CHECKING
from unittest import mock
from urllib.parse import urlencode

import django
import pytest
from django.test import Client, override_settings
from django.urls import reverse
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.boards.gateways import board_gateway
from apps.integrations.domain.exceptions import SpamCheckFailed, SpamCheckUnavailable
from apps.integrations.domain.form_sending import SENDER_LIMIT
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json, parse_form
from apps.integrations.factories import FormIntegrationFactory, IntegrationFactory
from apps.integrations.gateways import captcha_gateway, delivery_gateway
from apps.integrations.models import Integration, IntegrationDelivery
from apps.integrations.usecases import apply_delivery
from apps.tasks.models import Task
from apps.workspaces.factories import a_person
from core._sentry_helpers import asgi_request, recording_sentry

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse

HOST = "testserver"
ORIGIN = f"http://{HOST}"
ANSWERS = {
    "subject": "Access to the finance dashboard",
    "details": "Please <b>help</b>",
    "email": "ana@example.com",
    "extra-0": "Access or account",
    "cf-turnstile-response": "turnstile-token",
}


@pytest.fixture
def captcha() -> Iterator[mock.Mock]:
    with mock.patch.object(captcha_gateway, "verify", autospec=True) as verify:
        yield verify


@pytest.fixture
def client() -> Client:
    """Anyone: no session. CSRF checks on, as a browser would meet them."""
    return Client(enforce_csrf_checks=True)


def _url(integration: Integration, embed: bool = False) -> str:
    url = reverse("integrations:public_form", args=[integration.public_id])
    return f"{url}?embed=1" if embed else url


def _token(client: Client, integration: Integration) -> str:
    page = client.get(_url(integration)).content.decode()
    match = re.search(r'name="token" value="([^"]+)"', page)
    assert match, "the page carries its submission token"
    return match.group(1)


def _post(
    client: Client,
    integration: Integration,
    answers: dict[str, str] | None = None,
    *,
    token: str | None = None,
    origin: str | None = ORIGIN,
    embed: bool = False,
    remote_addr: str = "127.0.0.1",
    headers: dict[str, str] | None = None,
) -> "_MonkeyPatchedWSGIResponse":
    data = {**(ANSWERS if answers is None else answers)}
    data["token"] = _token(client, integration) if token is None else token
    sent = dict(headers or {})
    if origin is not None:
        sent["Origin"] = origin
    return client.post(_url(integration, embed), data, headers=sent, REMOTE_ADDR=remote_addr)


def _deliveries(integration: Integration) -> int:
    return IntegrationDelivery.objects.filter(integration=integration).count()


@pytest.mark.integration
@pytest.mark.django_db
class TestPage:
    def test_shows_the_form_with_its_fields_and_the_spam_check(self, client: Client) -> None:
        integration = FormIntegrationFactory.create()

        response = client.get(_url(integration))

        page = response.content.decode()
        assert response.status_code == 200
        assert "<h1" in page and "Send us a request" in page
        for name in ("subject", "details", "email", "extra-0"):
            assert f'name="{name}"' in page
        assert "(optional)" in page
        assert 'class="cf-turnstile' in page and 'data-sitekey="1x00000000000000000000AA"' in page
        assert 'data-action="public-form"' in page
        assert "challenges.cloudflare.com/turnstile/v0/api.js" in page
        assert "Form by Symban" in page

    def test_needs_no_session_and_sets_no_cookie(self, client: Client) -> None:
        integration = FormIntegrationFactory.create()

        response = client.get(_url(integration))

        assert response.status_code == 200
        assert response.cookies == {}
        assert "no-cache" in response["Cache-Control"]

    def test_embedded_hides_the_brand(self, client: Client) -> None:
        integration = FormIntegrationFactory.create()

        page = client.get(_url(integration, embed=True)).content.decode()

        assert "Form by Symban" not in page
        assert "?embed=1" in page  # the POST stays embedded

    def test_only_the_listed_sites_may_frame_it(self, client: Client) -> None:
        form = parse_form(
            {**form_json(DEFAULT_FORM), "embed_origins": ["https://acme.com", "https://b.io"]}
        )
        integration = FormIntegrationFactory.create(form=form_json(form))

        response = client.get(_url(integration, embed=True))

        assert (
            response["Content-Security-Policy"] == "frame-ancestors https://acme.com https://b.io"
        )
        assert "X-Frame-Options" not in response

    def test_with_no_site_listed_no_one_may_frame_it(self, client: Client) -> None:
        integration = FormIntegrationFactory.create()

        response = client.get(_url(integration))

        assert response["Content-Security-Policy"] == "frame-ancestors 'none'"

    def test_switched_off_is_gone(self, client: Client) -> None:
        integration = FormIntegrationFactory.create(enabled=False)

        response = client.get(_url(integration))

        assert response.status_code == 410
        assert "This form is closed" in response.content.decode()
        assert 'name="token"' not in response.content.decode()

    def test_on_an_archived_board_it_is_closed_and_stays_enabled(self, client: Client) -> None:
        # K157.3: closed while the board is archived, `enabled` untouched.
        integration = FormIntegrationFactory.create()
        board_gateway.set_archived(integration.board_id, a_person())

        response = client.get(_url(integration))

        assert response.status_code == 410
        assert "This form is closed" in response.content.decode()
        assert 'name="token"' not in response.content.decode()
        assert Integration.objects.get(pk=integration.pk).enabled is True

    @override_settings(TURNSTILE_SECRET_KEY="")
    def test_without_the_spam_check_it_is_unavailable(self, client: Client) -> None:
        integration = FormIntegrationFactory.create()

        response = client.get(_url(integration))

        assert response.status_code == 503
        assert "not taking requests yet" in response.content.decode()

    def test_an_unknown_link_is_not_found(self, client: Client) -> None:
        response = client.get("/f/ig_nothing_here/")

        assert response.status_code == 404
        assert "Form not found" in response.content.decode()
        assert response["Content-Security-Policy"] == "frame-ancestors 'none'"

    def test_a_webhook_integration_has_no_page(self, client: Client) -> None:
        response = client.get(_url(IntegrationFactory.create()))

        assert response.status_code == 404


@pytest.mark.integration
@pytest.mark.django_db
class TestSending:
    def test_a_good_sending_says_sent_and_makes_one_task(
        self,
        client: Client,
        captcha: mock.Mock,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        integration = FormIntegrationFactory.create()

        with django_capture_on_commit_callbacks(execute=True):
            response = _post(client, integration, remote_addr="203.0.113.7")

        page = response.content.decode()
        assert response.status_code == 200
        assert "Request sent" in page and "Thanks! The team will reply by email." in page
        assert "Send another" in page
        captcha.assert_called_once_with("turnstile-token", "203.0.113.7", HOST)
        apply_delivery.execute(IntegrationDelivery.objects.get().pk)
        task = Task.objects.get()
        assert task.title == "Access to the finance dashboard"
        assert task.description.startswith("Please \\<b\\>help\\</b\\>")
        assert not task.assignees.exists()

    def test_replay_a_double_click_is_one_delivery_and_both_say_sent(
        self, client: Client, captcha: mock.Mock
    ) -> None:
        integration = FormIntegrationFactory.create()
        token = _token(client, integration)

        first = _post(client, integration, token=token)
        second = _post(client, integration, token=token)

        for response in (first, second):
            assert response.status_code == 200
            assert "Request sent" in response.content.decode()
        assert _deliveries(integration) == 1
        assert captcha.call_count == 1

    def test_the_proxys_client_ip_is_used_when_configured(
        self, client: Client, captcha: mock.Mock
    ) -> None:
        integration = FormIntegrationFactory.create()

        with override_settings(CLIENT_IP_HEADER="HTTP_X_REAL_IP"):
            _post(
                client, integration, headers={"X-Real-IP": "198.51.100.4"}, remote_addr="10.0.0.2"
            )

        assert captcha.call_args.args[1] == "198.51.100.4"

    def test_wrong_answers_come_back_marked_with_what_was_typed(
        self, client: Client, captcha: mock.Mock
    ) -> None:
        integration = FormIntegrationFactory.create()

        response = _post(client, integration, {**ANSWERS, "subject": "", "email": "nope"})

        page = response.content.decode()
        assert response.status_code == 422
        assert 'role="alert"' in page and "Check 2 fields" in page
        assert page.count('aria-invalid="true"') == 2
        assert "This field is required." in page
        assert 'value="nope"' in page and "Please &lt;b&gt;help&lt;/b&gt;" in page
        assert _deliveries(integration) == 0
        captcha.assert_not_called()

    def test_a_failed_spam_check_keeps_the_answers(
        self, client: Client, captcha: mock.Mock
    ) -> None:
        integration = FormIntegrationFactory.create()
        captcha.side_effect = SpamCheckFailed()

        response = _post(client, integration)

        page = response.content.decode()
        assert response.status_code == 422
        assert "not a bot" in page and 'value="Access to the finance dashboard"' in page
        assert _deliveries(integration) == 0

    def test_cloudflare_out_of_reach_is_our_error(self, client: Client, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        captcha.side_effect = SpamCheckUnavailable()

        response = _post(client, integration)

        assert response.status_code == 503
        assert "on our side" in response.content.decode()
        assert _deliveries(integration) == 0

    def test_an_expired_page_keeps_the_answers_with_a_new_token(
        self, client: Client, captcha: mock.Mock
    ) -> None:
        integration = FormIntegrationFactory.create()

        response = _post(client, integration, token="expired-or-forged")

        page = response.content.decode()
        assert response.status_code == 422
        assert "open for a long time" in page
        assert 'value="Access to the finance dashboard"' in page
        assert re.search(r'name="token" value="[^"]+:[^"]+"', page)
        assert _deliveries(integration) == 0

    def test_too_many_keeps_the_answers(self, client: Client, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()
        for _ in range(SENDER_LIMIT.limit):
            _post(client, integration)

        response = _post(client, integration)

        page = response.content.decode()
        assert response.status_code == 429
        assert "Too many requests" in page and 'value="Access to the finance dashboard"' in page
        assert _deliveries(integration) == SENDER_LIMIT.limit

    def test_a_post_from_another_site_is_refused(self, client: Client, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()

        response = _post(client, integration, origin="https://evil.example")

        assert response.status_code == 403
        assert _deliveries(integration) == 0
        captcha.assert_not_called()

    def test_a_body_too_large_is_refused_unread(self, client: Client, captcha: mock.Mock) -> None:
        integration = FormIntegrationFactory.create()

        response = _post(client, integration, {**ANSWERS, "details": "x" * 70_000})

        assert response.status_code == 413
        assert _deliveries(integration) == 0

    def test_a_form_switched_off_meanwhile_is_gone(
        self, client: Client, captcha: mock.Mock
    ) -> None:
        integration = FormIntegrationFactory.create()
        token = _token(client, integration)
        Integration.objects.filter(pk=integration.pk).update(enabled=False)

        response = _post(client, integration, token=token)

        assert response.status_code == 410
        assert _deliveries(integration) == 0

    def test_put_is_not_allowed(self, client: Client) -> None:
        assert client.put(_url(FormIntegrationFactory.create())).status_code == 405


@pytest.mark.integration
@pytest.mark.django_db
class TestNothingPersonalInLogs:
    def test_no_ip_or_email_reaches_a_log(
        self, client: Client, captcha: mock.Mock, caplog: pytest.LogCaptureFixture
    ) -> None:
        integration = FormIntegrationFactory.create()
        caplog.set_level(logging.DEBUG)
        captcha.side_effect = SpamCheckUnavailable()

        _post(client, integration, remote_addr="203.0.113.7")
        captcha.side_effect = None
        _post(client, integration, remote_addr="203.0.113.7")
        _post(client, integration, {"subject": ""}, remote_addr="203.0.113.7")

        for text in ("203.0.113.7", "ana@example.com", "finance dashboard"):
            assert text not in caplog.text


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestNothingPersonalInSentry:
    """Through the real ASGI handler Sentry wraps (as in test_views): the
    request runs on another connection, so the rows must be committed."""

    def test_a_crash_sends_sentry_no_answer_email_or_ip(
        self,
        client: Client,
        captcha: mock.Mock,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        integration = FormIntegrationFactory.create()
        token = _token(client, integration)
        # get_asgi_application() runs django.setup(), which would re-apply
        # LOGGING and drop the capture's handler (as in test_views).
        monkeypatch.setattr(django, "setup", lambda *args, **kwargs: None)
        caplog.set_level(logging.DEBUG)
        caplog.set_level(logging.DEBUG, logger="django.request")
        monkeypatch.setattr(logging.getLogger("django.request"), "handlers", [caplog.handler])
        monkeypatch.setattr(delivery_gateway, "insert_received", _crash)
        body = urlencode({**ANSWERS, "token": token}).encode()

        with recording_sentry() as sentry_events:
            status = asgi_request(
                "POST",
                _url(integration),
                body=body,
                content_type="application/x-www-form-urlencoded",
                origin="http://testserver",
                x_real_ip="198.51.100.4",
            )
            events = sentry_events()

        assert status == 500
        [event] = events
        assert "data" not in event["request"]
        assert "Internal Server Error" in caplog.text
        for leak in ("ana@example.com", "finance dashboard", "198.51.100.4", "203.0.113.9"):
            assert leak not in repr(events)
            assert leak not in caplog.text


def _crash(*args: object, **kwargs: object) -> None:
    raise RuntimeError("database is down")

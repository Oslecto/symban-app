import json
import logging
import socket
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from django.utils.timezone import now

from apps.lifecycle._onboarding_helpers import (
    EMAIL,
    SECRET,
    FakeIntegration,
    an_event,
    row_of,
    serving,
)
from apps.lifecycle.domain.onboarding import OnboardingStatus, signature
from apps.lifecycle.gateways import onboarding_webhook_gateway
from apps.lifecycle.usecases import send_onboarding_event


@pytest.fixture
def integration(settings: Any) -> Iterator[FakeIntegration]:
    """The integration's public URL, on a local server. Any: pytest-django's
    settings fixture."""
    with serving() as fake:
        settings.ONBOARDING_EVENTS_URL = fake.url
        settings.ONBOARDING_EVENTS_SECRET = SECRET
        yield fake


@pytest.mark.integration
@pytest.mark.django_db
class TestSend:
    def test_posts_the_signed_event_and_marks_it_sent(self, integration: FakeIntegration) -> None:
        row = an_event(kind="signup")

        result = send_onboarding_event.execute(row.pk)

        [(headers, body)] = integration.received
        assert headers["X-Symban-Signature"] == signature(SECRET, body)
        assert headers["X-Request-Id"] == f"onb-signup-{row.person_id}"
        assert headers["Content-Type"] == "application/json"
        sent = json.loads(body)
        assert (sent["event"], sent["user_id"], sent["email"], sent["method"]) == (
            "signup",
            row.person_id,
            EMAIL,
            "public",
        )
        assert sent["workspace"] == {"id": row.workspace_id, "name": row.workspace.name}
        stored = row_of(row)
        assert (result, stored.status, stored.attempts, stored.last_error) == (
            OnboardingStatus.SENT,
            "sent",
            1,
            "",
        )
        assert stored.sent_at is not None

    def test_replay_send_onboarding_event(self, integration: FakeIntegration) -> None:
        row = an_event()

        send_onboarding_event.execute(row.pk)
        again = send_onboarding_event.execute(row.pk)

        assert (again, len(integration.received), row_of(row).status) == (None, 1, "sent")

    def test_a_duplicate_answer_is_sent_too(self, integration: FakeIntegration) -> None:
        integration.statuses = [200]
        row = an_event()

        send_onboarding_event.execute(row.pk)

        assert row_of(row).status == "sent"

    @pytest.mark.parametrize(("status", "error"), [(503, "http_503"), (429, "http_429")])
    def test_a_server_error_goes_back_to_pending(
        self, integration: FakeIntegration, status: int, error: str
    ) -> None:
        integration.statuses = [status]
        row = an_event()

        result = send_onboarding_event.execute(row.pk)

        stored = row_of(row)
        assert (result, stored.status, stored.attempts, stored.last_error) == (
            OnboardingStatus.PENDING,
            "pending",
            1,
            error,
        )

    def test_no_answer_goes_back_to_pending(self, settings: Any) -> None:
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            port = closed.getsockname()[1]
        settings.ONBOARDING_EVENTS_URL = f"http://127.0.0.1:{port}/hooks/ig_x/"
        settings.ONBOARDING_EVENTS_SECRET = SECRET
        row = an_event()

        send_onboarding_event.execute(row.pk)

        stored = row_of(row)
        assert (stored.status, stored.last_error) == ("pending", "network")

    def test_a_timeout_goes_back_to_pending(
        self, integration: FakeIntegration, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(onboarding_webhook_gateway, "TIMEOUT_SECONDS", 0.2)
        integration.delay = 1.0
        row = an_event()

        send_onboarding_event.execute(row.pk)

        stored = row_of(row)
        assert (stored.status, stored.last_error) == ("pending", "timeout")

    @pytest.mark.parametrize("status", [401, 410])
    def test_a_configuration_error_fails_and_warns_without_the_body(
        self, integration: FakeIntegration, status: int, caplog: pytest.LogCaptureFixture
    ) -> None:
        integration.statuses = [status]
        row = an_event()

        with caplog.at_level(logging.DEBUG):
            result = send_onboarding_event.execute(row.pk)

        stored = row_of(row)
        assert (result, stored.status, stored.last_error) == (
            OnboardingStatus.FAILED,
            "failed",
            f"http_{status}",
        )
        assert f"http_{status}" in caplog.text
        assert EMAIL not in caplog.text
        assert SECRET not in caplog.text

    @pytest.mark.parametrize("status", [301, 302, 307, 308])
    def test_a_redirect_is_not_followed_and_fails(
        self, integration: FakeIntegration, status: int
    ) -> None:
        """A URL that redirects (a missing trailing slash, an old domain)
        is the integration's configuration: one POST, a clear failure."""
        integration.statuses = [status]
        row = an_event()

        result = send_onboarding_event.execute(row.pk)

        stored = row_of(row)
        assert (result, stored.status, stored.last_error, len(integration.received)) == (
            OnboardingStatus.FAILED,
            "failed",
            f"http_{status}",
            1,
        )

    def test_a_row_being_sent_by_another_run_is_left_alone(
        self, integration: FakeIntegration
    ) -> None:
        row = an_event(status="sending", claimed_at=now() - timedelta(minutes=1))

        assert send_onboarding_event.execute(row.pk) is None
        assert integration.received == []

    def test_a_row_that_is_gone_posts_nothing(self, integration: FakeIntegration) -> None:
        assert send_onboarding_event.execute(999_999) is None
        assert integration.received == []

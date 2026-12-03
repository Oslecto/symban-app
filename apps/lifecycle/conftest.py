from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone
from django_q.conf import Conf

from apps.accounts.domain.emails import OutgoingEmail
from apps.lifecycle.domain.emails import GROWTH_MARKER, EmailKind
from apps.lifecycle.gateways import message_gateway


@pytest.fixture(autouse=True)
def queue_jobs_instead_of_running_them(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Dev settings run django-q jobs inline (`sync`). Here a job must land
    in the queue, so tests can assert it was enqueued and decide when the
    worker runs."""
    monkeypatch.setattr(Conf, "SYNC", False)
    yield


@pytest.fixture(autouse=True)
def email_settings(settings: Any) -> None:
    """Links on a public host and a sender, as in production. Any:
    pytest-django's settings wrapper is untyped."""
    settings.PUBLIC_BASE_URL = "https://symban.example"
    settings.DEFAULT_FROM_EMAIL = "Symban <no-reply@symban.example>"


@pytest.fixture
def emails_on(settings: Any) -> None:
    """The emails on, from a start a month ago, no workspace left out."""
    settings.LIFECYCLE_EMAILS_ENABLED = True
    settings.LIFECYCLE_EMAILS_START = timezone.now() - timedelta(days=30)
    settings.LIFECYCLE_EMAILS_EXCLUDED_WORKSPACES = ()


@pytest.fixture
def unapproved_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real templates with one text waiting for approval again: the body
    is a placeholder, as a new text would ship before the owner approves it."""
    render = message_gateway.lifecycle_email

    def with_placeholder(kind: EmailKind, to: str, unsubscribe: str) -> OutgoingEmail:
        email = render(kind, to, unsubscribe)
        return replace(email, html=f"{email.html}<p>{GROWTH_MARKER} new body]</p>")

    monkeypatch.setattr(message_gateway, "lifecycle_email", with_placeholder)

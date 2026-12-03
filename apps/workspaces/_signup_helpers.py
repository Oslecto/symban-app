"""Builders and readers shared by the sign-up tests (K166.1)."""

from datetime import timedelta
from typing import Any

from django.utils.timezone import now

from apps.workspaces.gateways import signup_gateway
from apps.workspaces.models import PendingSignup

EMAIL = "ana@example.com"
PASSWORD = "a-long-passphrase-9"  # pragma: allowlist secret


def open_signup_settings(settings: Any) -> None:
    """Everything sign-up needs on: the switch, a mailer with a public base
    URL (locmem in the tests) and Cloudflare's always-pass test keys. Any:
    pytest-django's settings fixture."""
    settings.SIGNUP_ENABLED = True
    settings.PUBLIC_BASE_URL = "https://symban.example"
    settings.TURNSTILE_SITE_KEY = "1x00000000000000000000AA"
    settings.TURNSTILE_SECRET_KEY = (
        "1x0000000000000000000000000000000AA"  # pragma: allowlist secret
    )


def a_pending_signup(
    email: str = EMAIL, *, sent: bool = True, device_id: str | None = None
) -> PendingSignup:
    """A sign-up row as the request stores it, its email already sent
    unless `sent` is false."""
    pk = signup_gateway.create(email, now(), device_id)
    if sent:
        PendingSignup.objects.filter(pk=pk).update(sent_at=now())
    return PendingSignup.objects.get(pk=pk)


def reload(pending: PendingSignup) -> PendingSignup:
    return PendingSignup.objects.get(pk=pending.pk)


def token_of(pending: PendingSignup) -> str:
    """The token in the row's emailed link."""
    return signup_gateway.link_for(pending).rstrip("/").rsplit("/", 1)[1]


def set_fields(pending: PendingSignup, **fields: Any) -> None:
    """Move a row straight to a state or into the past, instead of mocking
    the clock. Any: model field values."""
    PendingSignup.objects.filter(pk=pending.pk).update(**fields)


def expire(pending: PendingSignup) -> None:
    set_fields(pending, expires_at=now() - timedelta(seconds=1))


def all_signups() -> list[PendingSignup]:
    return list(PendingSignup.objects.order_by("pk"))


def signup_jobs(callbacks: list[Any]) -> int:
    """How many sign-up emails a transaction queued, from its on_commit
    callbacks. Any: the callables pytest-django captured."""
    return sum("enqueue_signup_email" in c.__qualname__ for c in callbacks)

"""Two "Allow sender" clicks at the same time keep both senders: the
second waits for the first's lock on the integration, then merges into the
list the first saved (no read-modify-write outside the lock). Each runs in
its own thread, so its own connection and transaction; the first keeps
its transaction open until released."""

import threading
import time
from collections.abc import Callable

import pytest
from django.db import connections, transaction

from apps.integrations._delivery_helpers import rejected_email
from apps.integrations.domain.email import EmailSettings, email_json
from apps.integrations.factories import EmailIntegrationFactory
from apps.integrations.models import Integration
from apps.integrations.usecases import allow_sender
from apps.workspaces.factories import a_person


def _in_thread(
    integration: Integration, delivery_id: int, hold: threading.Event | None = None
) -> tuple[threading.Thread, dict[str, str]]:
    result: dict[str, str] = {}
    actor = a_person()

    def run() -> None:
        try:
            with transaction.atomic():
                result["allowed"] = allow_sender.execute(
                    integration.board.workspace_id, integration.pk, delivery_id, actor=actor
                )
                if hold is not None:
                    hold.wait(timeout=10)
        finally:
            connections.close_all()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


# transaction=True: each thread commits on its own connection.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_two_concurrent_allows_keep_both_senders() -> None:
    inbox = EmailIntegrationFactory.create(
        email=email_json(EmailSettings(allowed_senders=("ana@example.com",)))
    )
    bob, carol = rejected_email(inbox, "bob@acme.com"), rejected_email(inbox, "carol@acme.com")
    release = threading.Event()
    first, first_result = _in_thread(inbox, bob.pk, hold=release)
    _wait_for(lambda: "allowed" in first_result)

    second, second_result = _in_thread(inbox, carol.pk)
    second.join(timeout=0.5)
    waited = second.is_alive()
    release.set()
    first.join(timeout=10)
    second.join(timeout=10)

    inbox.refresh_from_db()
    assert waited is True
    assert (first_result, second_result) == (
        {"allowed": "bob@acme.com"},
        {"allowed": "carol@acme.com"},
    )
    assert inbox.email["allowed_senders"] == ["ana@example.com", "bob@acme.com", "carol@acme.com"]

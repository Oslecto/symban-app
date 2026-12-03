"""Two jobs for one account at the same time send one email: the second
waits for the first's lock on the account (candidates_for_update), then
sees its claim and the five-minute limit holds. Each job runs in its own
thread, so its own connection and transaction; the first keeps its
transaction open until released."""

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from django.core import mail
from django.db import connections, transaction

from apps.accounts._reset_helpers import a_request, a_user
from apps.accounts.usecases import send_password_reset_email


def _in_thread(
    reset_email_id: int, hold: threading.Event | None = None
) -> tuple[threading.Thread, dict[str, bool]]:
    result: dict[str, bool] = {}

    def run() -> None:
        try:
            with transaction.atomic():
                result["sent"] = send_password_reset_email.execute(reset_email_id)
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
def test_a_concurrent_second_job_waits_and_sends_nothing(settings: Any) -> None:
    settings.PUBLIC_BASE_URL = "https://symban.app"
    a_user()
    first_row, second_row = a_request(), a_request()
    release = threading.Event()
    first, first_result = _in_thread(first_row.pk, hold=release)
    _wait_for(lambda: "sent" in first_result)

    second, second_result = _in_thread(second_row.pk)
    second.join(timeout=0.5)
    waited = second.is_alive()
    release.set()
    first.join(timeout=10)
    second.join(timeout=10)

    assert waited is True
    assert (first_result, second_result) == ({"sent": True}, {"sent": False})
    assert len(mail.outbox) == 1

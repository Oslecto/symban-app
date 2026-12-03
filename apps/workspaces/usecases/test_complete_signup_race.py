"""Two submits of one sign-up link at the same time make one account.

Each runs in its own thread, so its own connection and transaction; the
first keeps its transaction open until released, and the second waits on
the link's row, then finds it used.
"""

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.db import connections, transaction

from apps.workspaces._signup_helpers import (
    EMAIL,
    PASSWORD,
    a_pending_signup,
    open_signup_settings,
    token_of,
)
from apps.workspaces.domain.exceptions import SignupLinkUnusable
from apps.workspaces.models import Membership
from apps.workspaces.usecases import complete_signup


def _in_thread(
    token: str, hold: threading.Event | None = None
) -> tuple[threading.Thread, dict[str, object]]:
    result: dict[str, object] = {}

    def run() -> None:
        try:
            with transaction.atomic():
                result["user"] = complete_signup.execute(token, "Ana", PASSWORD, None)
                if hold is not None:
                    hold.wait(timeout=10)
        except Exception as exc:
            result["error"] = exc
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
def test_replay_concurrent_submits_of_one_link_make_one_account(settings: Any) -> None:
    open_signup_settings(settings)
    token = token_of(a_pending_signup())
    release = threading.Event()
    first_thread, first_result = _in_thread(token, hold=release)
    _wait_for(lambda: "user" in first_result)

    second_thread, second_result = _in_thread(token)
    second_thread.join(timeout=0.5)
    waited = second_thread.is_alive()
    release.set()
    first_thread.join(timeout=10)
    second_thread.join(timeout=10)

    assert (User.objects.filter(email__iexact=EMAIL).count(), waited) == (1, True)
    assert isinstance(second_result.get("error"), SignupLinkUnusable)
    assert Membership.objects.count() == 1

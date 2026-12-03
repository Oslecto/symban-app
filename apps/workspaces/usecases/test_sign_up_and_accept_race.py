"""Two invitations for one new email, accepted together, make one account.

Username uniqueness serializes that when the username is the email. An
email longer than a username is stored as invited-<id>, so the usernames
differ and both accepts used to insert (K146). Each accept runs in its
own thread, so its own connection and transaction; the first keeps its
transaction open until released.
"""

import threading
import time
from collections.abc import Callable

import pytest
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.db import connections, transaction

from apps.workspaces._accept_helpers import Invited, status_of
from apps.workspaces._invitations_helpers import set_fields
from apps.workspaces.domain.exceptions import AccountExists
from apps.workspaces.usecases import sign_up_and_accept

PASSWORD = "a-long-passphrase-9"  # pragma: allowlist secret
LONG_EMAIL = "a" * 150 + "@example.com"


def _in_thread(
    token: str, hold: threading.Event | None = None
) -> tuple[threading.Thread, dict[str, object]]:
    result: dict[str, object] = {}

    def run() -> None:
        try:
            with transaction.atomic():
                result["user"] = sign_up_and_accept.execute(token, "Ana Lima", PASSWORD)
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


def _two_invites(email: str) -> tuple[Invited, Invited]:
    first, second = Invited(), Invited()
    set_fields(first.invitation, email=email)
    set_fields(second.invitation, email=email)
    return first, second


# transaction=True: each thread commits on its own connection.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "email",
    [
        pytest.param("ana@example.com", id="short"),
        pytest.param(LONG_EMAIL, id="longer-than-a-username"),
    ],
)
def test_replay_concurrent_accepts_of_one_email_make_one_account(email: str) -> None:
    first, second = _two_invites(email)
    release = threading.Event()
    first_thread, first_result = _in_thread(first.token, hold=release)
    _wait_for(lambda: "user" in first_result)

    second_thread, second_result = _in_thread(second.token)
    second_thread.join(timeout=0.5)
    waited = second_thread.is_alive()
    release.set()
    first_thread.join(timeout=10)
    second_thread.join(timeout=10)

    users = list(User.objects.filter(email__iexact=email))
    assert (len(users), waited) == (1, True)
    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    assert isinstance(second_result.get("error"), AccountExists)
    assert authenticate(None, email=email, password=PASSWORD) == users[0]
    assert sorted(status_of(row) for row in (first.invitation, second.invitation)) == [
        "accepted",
        "pending",
    ]

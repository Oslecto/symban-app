from typing import TYPE_CHECKING

import pytest
from django.db import connection, transaction
from django.db.backends.utils import CursorWrapper

from apps.accounts.gateways import email_change_gateway
from apps.workspaces.gateways import person_gateway

if TYPE_CHECKING:
    from django.db.backends.utils import _ExecuteParameters

MIXED = "Ana@Example.COM"
LOWER = "ana@example.com"


def _record_locks(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, object]]:
    recorded: list[tuple[str, object]] = []
    real_execute = CursorWrapper.execute

    def execute(self: CursorWrapper, sql: str, params: "_ExecuteParameters" = None) -> object:
        if "pg_advisory_xact_lock" in sql:
            recorded.append((sql, params))
        return real_execute(self, sql, params)

    monkeypatch.setattr(CursorWrapper, "execute", execute)
    return recorded


@pytest.mark.integration
@pytest.mark.django_db
def test_signup_and_email_change_lock_the_same_key(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded = _record_locks(monkeypatch)

    with transaction.atomic():
        email_change_gateway.lock_address(MIXED)
    person_gateway.create_account("lock-user", LOWER, "Ana", "a-long-passphrase-9")

    assert len(recorded) == 2
    (email_sql, email_params), (signup_sql, signup_params) = recorded
    assert email_sql == signup_sql
    assert "hashtext(lower(%s))" in email_sql
    assert email_params == [MIXED]
    assert signup_params == [LOWER]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT hashtext(lower(%s)) = hashtext(lower(%s))",
            [MIXED, LOWER],
        )
        same = cursor.fetchone()
    assert same == (True,)

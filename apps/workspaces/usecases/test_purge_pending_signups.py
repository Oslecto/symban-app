import pytest

from apps.workspaces._signup_helpers import a_pending_signup, all_signups, expire
from apps.workspaces.usecases import purge_pending_signups


@pytest.mark.integration
@pytest.mark.django_db
class TestPurgePendingSignups:
    def test_deletes_the_expired_rows_only(self) -> None:
        old, live = a_pending_signup(), a_pending_signup()
        expire(old)

        assert purge_pending_signups.execute() == 1

        assert [row.pk for row in all_signups()] == [live.pk]

    def test_idempotent_a_second_run_deletes_nothing(self) -> None:
        expire(a_pending_signup())

        assert [purge_pending_signups.execute() for _ in range(2)] == [1, 0]

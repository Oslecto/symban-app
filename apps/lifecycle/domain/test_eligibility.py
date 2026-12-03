from datetime import UTC, datetime, timedelta

import pytest

from apps.lifecycle.domain.eligibility import due_email
from apps.lifecycle.domain.emails import EmailKind, Owner
from apps.lifecycle.domain.timing import ACTIVATION_DELAY, REACTIVATION_IDLE

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def an_owner(
    *,
    joined_ago: timedelta = timedelta(days=30),
    has_agent: bool = False,
    last_write_ago: timedelta | None = None,
) -> Owner:
    return Owner(
        person_id=7,
        workspace_id=3,
        joined_at=NOW - joined_ago,
        has_agent=has_agent,
        last_write_at=None if last_write_ago is None else NOW - last_write_ago,
    )


@pytest.mark.unit
class TestActivation:
    def test_due_once_the_delay_has_passed_with_no_agent_and_no_write(self) -> None:
        assert due_email(an_owner(joined_ago=ACTIVATION_DELAY), NOW) is EmailKind.ACTIVATION

    def test_not_due_before_the_delay(self) -> None:
        owner = an_owner(joined_ago=ACTIVATION_DELAY - timedelta(seconds=1))
        assert due_email(owner, NOW) is None

    def test_not_due_once_an_agent_connected(self) -> None:
        assert due_email(an_owner(has_agent=True), NOW) is None

    def test_follows_the_delay_it_is_given(self) -> None:
        owner = an_owner(joined_ago=timedelta(hours=2))
        assert due_email(owner, NOW, activation_delay=timedelta(hours=1)) is EmailKind.ACTIVATION


@pytest.mark.unit
class TestReactivation:
    def test_due_after_the_idle_period_since_the_last_write(self) -> None:
        owner = an_owner(last_write_ago=REACTIVATION_IDLE)
        assert due_email(owner, NOW) is EmailKind.REACTIVATION

    def test_due_with_an_agent_connected_too(self) -> None:
        owner = an_owner(has_agent=True, last_write_ago=timedelta(days=10))
        assert due_email(owner, NOW) is EmailKind.REACTIVATION

    def test_not_due_while_the_workspace_is_written(self) -> None:
        owner = an_owner(last_write_ago=REACTIVATION_IDLE - timedelta(seconds=1))
        assert due_email(owner, NOW) is None

    def test_follows_the_idle_period_it_is_given(self) -> None:
        owner = an_owner(last_write_ago=timedelta(days=1))
        due = due_email(owner, NOW, reactivation_idle=timedelta(hours=12))
        assert due is EmailKind.REACTIVATION


@pytest.mark.unit
def test_timing_is_24_hours_and_3_days() -> None:
    assert (timedelta(hours=24), timedelta(days=3)) == (ACTIVATION_DELAY, REACTIVATION_IDLE)

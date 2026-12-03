from datetime import UTC, datetime, timedelta

import pytest

from apps.accounts.domain.exceptions import BlankResetEmail
from apps.accounts.domain.reset import (
    KEEP_FOR,
    RESEND_WINDOW,
    ResetCandidate,
    eligible_user,
    idempotency_key,
    may_send,
    normalize_email,
)

ANA = ResetCandidate(user_id=7, is_active=True, has_usable_password=True)
NOW = datetime(2026, 11, 7, 12, 0, tzinfo=UTC)


@pytest.mark.unit
class TestEligibleUser:
    def test_the_one_active_account_with_a_password(self) -> None:
        assert eligible_user([ANA]) == 7

    def test_nobody_without_an_account(self) -> None:
        assert eligible_user([]) is None

    def test_nobody_when_two_accounts_share_the_email(self) -> None:
        twin = ResetCandidate(user_id=8, is_active=True, has_usable_password=True)

        assert eligible_user([ANA, twin]) is None

    def test_nobody_for_an_inactive_account(self) -> None:
        inactive = ResetCandidate(user_id=7, is_active=False, has_usable_password=True)

        assert eligible_user([inactive]) is None

    def test_nobody_for_an_account_without_a_usable_password(self) -> None:
        no_password = ResetCandidate(user_id=7, is_active=True, has_usable_password=False)

        assert eligible_user([no_password]) is None


@pytest.mark.unit
class TestMaySend:
    def test_yes_when_never_asked(self) -> None:
        assert may_send(None, NOW) is True

    def test_no_inside_the_window(self) -> None:
        assert may_send(NOW - RESEND_WINDOW + timedelta(seconds=1), NOW) is False

    def test_yes_once_the_window_is_over(self) -> None:
        assert may_send(NOW - RESEND_WINDOW, NOW) is True

    def test_the_window_is_five_minutes(self) -> None:
        assert timedelta(minutes=5) == RESEND_WINDOW


@pytest.mark.unit
class TestNormalizeEmail:
    def test_trims_and_lowercases(self) -> None:
        assert normalize_email("  Ana@Example.COM ") == "ana@example.com"

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_refuses_a_blank_email(self, blank: str) -> None:
        # A blank email would match every account without one.
        with pytest.raises(BlankResetEmail):
            normalize_email(blank)


@pytest.mark.unit
def test_rows_outlive_the_resend_window() -> None:
    # The purge must never delete a row the rate limit still reads.
    assert timedelta(days=1) == KEEP_FOR
    assert KEEP_FOR > RESEND_WINDOW


@pytest.mark.unit
def test_idempotency_key_names_the_request_row() -> None:
    # One key per reset request: every send of that row, replays included,
    # carries the same key, and no two requests share one.
    assert idempotency_key(42) == "password-reset/42"

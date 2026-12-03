from datetime import UTC, datetime, timedelta

import pytest

from apps.accounts.domain.email_change import (
    CONFIRMATION_ADDRESS_MAX,
    CONFIRMATION_USER_MAX,
    EMAIL_CHANGE_LIFETIME,
    EMAIL_MAX_LENGTH,
    PASSWORD_ATTEMPT_LIMIT,
    PASSWORD_MAX_LENGTH,
    confirmation_idempotency_key,
    confirmation_sends_blocked,
    expires_at,
    hash_token,
    is_expired,
    normalize_login_email,
    notice_idempotency_key,
    password_checks_blocked,
    same_login_email,
    screen_current_password,
)
from apps.accounts.domain.exceptions import (
    BlankCurrentPassword,
    CurrentPasswordIncorrect,
    InvalidLoginEmail,
)

SENT = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)


@pytest.mark.unit
class TestNormalizeLoginEmail:
    def test_trims_and_lowercases(self) -> None:
        assert normalize_login_email("  Ana@Example.COM ") == "ana@example.com"

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_blank_asks_for_the_new_email(self, blank: str) -> None:
        with pytest.raises(InvalidLoginEmail, match="Enter the new email"):
            normalize_login_email(blank)

    @pytest.mark.parametrize(
        "email",
        [
            "ana@example.com\n",
            "ana@example.com\x00",
            "ana\u200b@example.com",
            "not-an-email",
            "a@b@example.com",
            "a b@example.com",
            "@example.com",
            f"{'a' * 65}@example.com",
            "a@",
            "a@localhost",
            "a@example.c",
            "a@example..com",
            "a@-example.com",
            "a@example-.com",
            "a" * (EMAIL_MAX_LENGTH + 1),
            "a@" + "İ" * 130 + ".co",
        ],
    )
    def test_rejects_a_malformed_address(self, email: str) -> None:
        with pytest.raises(InvalidLoginEmail, match="Enter a valid email address"):
            normalize_login_email(email)


@pytest.mark.unit
def test_same_login_email_ignores_case_and_surrounding_space() -> None:
    assert same_login_email("  Ana@Example.com ", "ana@example.com") is True
    assert same_login_email("ana@example.com", "bia@example.com") is False


@pytest.mark.unit
class TestScreenCurrentPassword:
    def test_empty_asks_for_the_password(self) -> None:
        with pytest.raises(BlankCurrentPassword, match="Enter your current password"):
            screen_current_password("")

    def test_a_nul_is_refused_without_quoting_it(self) -> None:
        with pytest.raises(CurrentPasswordIncorrect, match="incorrect"):
            screen_current_password("correct\x00horse")

    def test_an_overlong_value_is_refused(self) -> None:
        with pytest.raises(CurrentPasswordIncorrect, match="incorrect"):
            screen_current_password("x" * (PASSWORD_MAX_LENGTH + 1))

    def test_a_normal_password_can_be_checked(self) -> None:
        screen_current_password("correct horse")


@pytest.mark.unit
def test_confirmation_sends_block_on_the_person_or_the_address() -> None:
    assert confirmation_sends_blocked(0, 0) is False
    assert confirmation_sends_blocked(CONFIRMATION_USER_MAX - 1, 0) is False
    assert confirmation_sends_blocked(CONFIRMATION_USER_MAX, 0) is True
    assert confirmation_sends_blocked(0, CONFIRMATION_ADDRESS_MAX) is True


@pytest.mark.unit
def test_password_checks_block_at_the_limit() -> None:
    assert password_checks_blocked(PASSWORD_ATTEMPT_LIMIT - 1) is False
    assert password_checks_blocked(PASSWORD_ATTEMPT_LIMIT) is True


@pytest.mark.unit
def test_token_hash_is_sha256_and_not_the_token() -> None:
    assert hash_token("raw-token") == hash_token("raw-token")
    assert hash_token("raw-token") != "raw-token"
    assert len(hash_token("raw-token")) == 64


@pytest.mark.unit
def test_a_link_expires_an_hour_after_it_is_sent() -> None:
    assert expires_at(SENT) == SENT + EMAIL_CHANGE_LIFETIME
    assert is_expired(expires_at(SENT), SENT + EMAIL_CHANGE_LIFETIME) is True
    assert is_expired(expires_at(SENT), SENT + timedelta(minutes=59)) is False


@pytest.mark.unit
def test_idempotency_keys_change_when_the_link_or_the_request_does() -> None:
    assert confirmation_idempotency_key(4, "abc") == "email-change-confirm/4/abc"
    assert confirmation_idempotency_key(4, "def") != confirmation_idempotency_key(4, "abc")
    assert notice_idempotency_key(4) == "email-change-notice/4"

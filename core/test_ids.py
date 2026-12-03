"""Tests for parse_positive_id (K192): only ASCII digits make an id."""

import pytest

from core.ids import MAX_ID_DIGITS, parse_positive_id

pytestmark = pytest.mark.unit


def test_parses_a_valid_id() -> None:
    assert parse_positive_id("42") == 42


def test_keeps_leading_zeros_as_the_same_id() -> None:
    # "?board=07" was 7 before K192; links already shared keep working.
    assert parse_positive_id("007") == 7


def test_parses_the_longest_id_allowed() -> None:
    assert parse_positive_id("9" * MAX_ID_DIGITS) == int("9" * MAX_ID_DIGITS)


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("²", id="superscript-two"),
        pytest.param("٣", id="arabic-indic-three"),
        pytest.param("1²", id="ascii-then-superscript"),
        pytest.param("", id="empty"),
        pytest.param("0", id="zero"),
        pytest.param("000", id="zeros"),
        pytest.param("-1", id="negative"),
        pytest.param("+1", id="plus-sign"),
        pytest.param(" 1", id="leading-space"),
        pytest.param("1_000", id="underscore"),
        pytest.param("1.0", id="decimal"),
        pytest.param("abc", id="word"),
        pytest.param("9" * (MAX_ID_DIGITS + 1), id="too-long"),
    ],
)
def test_refuses_what_is_not_a_positive_ascii_id(raw: str) -> None:
    assert parse_positive_id(raw) is None


def test_the_cap_fits_a_postgres_bigint() -> None:
    # Any id under the cap reaches the ORM without overflowing a bigint column.
    assert int("9" * MAX_ID_DIGITS) < 2**63

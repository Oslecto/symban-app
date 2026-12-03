import pytest

from apps.lifecycle.domain.emails import EmailKind, has_placeholder, idempotency_key


@pytest.mark.unit
class TestHasPlaceholder:
    def test_finds_the_marker_in_any_part(self) -> None:
        assert has_placeholder("Welcome", "Hi", "<p>[GROWTH: body]</p>") is True

    def test_is_false_for_final_texts(self) -> None:
        assert has_placeholder("Welcome", "Connect your first agent", "<p>Hi</p>") is False


@pytest.mark.unit
def test_idempotency_key_is_fixed_per_kind_and_person() -> None:
    assert idempotency_key(EmailKind.REACTIVATION, 42) == "lifecycle-reactivation-42"

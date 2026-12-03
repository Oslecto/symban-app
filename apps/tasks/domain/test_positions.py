import pytest

from apps.tasks.domain.exceptions import InvalidTaskPosition
from apps.tasks.domain.positions import target_position


@pytest.mark.unit
class TestTargetPosition:
    def test_none_is_the_bottom(self) -> None:
        assert target_position(None, 3) == 3

    @pytest.mark.parametrize(("requested", "expected"), [(0, 0), (2, 2), (3, 3)])
    def test_keeps_a_position_inside_the_column(self, requested: int, expected: int) -> None:
        assert target_position(requested, 3) == expected

    def test_clamps_past_the_end_to_the_bottom(self) -> None:
        assert target_position(9, 3) == 3

    def test_rejects_a_negative_position(self) -> None:
        with pytest.raises(InvalidTaskPosition, match=r"^Task position must be 0 or more\.$"):
            target_position(-1, 3)

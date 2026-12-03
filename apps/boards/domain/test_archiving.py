import pytest

from apps.boards.domain.archiving import board_after, check_archivable, is_archivable
from apps.boards.domain.exceptions import LastActiveBoard


@pytest.mark.unit
class TestCheckArchivable:
    def test_passes_while_another_board_stays_active(self) -> None:
        check_archivable([3, 7], 3)
        assert is_archivable([3, 7], 3) is True

    def test_the_last_active_board_is_not_archivable(self) -> None:
        assert is_archivable([3], 3) is False

    @pytest.mark.parametrize("active", [[3], []])
    def test_refuses_the_last_active_board(self, active: list[int]) -> None:
        with pytest.raises(LastActiveBoard, match="A workspace keeps at least one active board"):
            check_archivable(active, 3)


@pytest.mark.unit
class TestBoardAfter:
    @pytest.mark.parametrize(
        ("ids", "archived", "after"),
        [
            ([1, 2, 3], 2, 3),
            ([1, 2, 3], 1, 2),
            ([1, 2, 3], 3, 2),
            ([1, 2], 9, 1),
            ([5], 5, None),
        ],
    )
    def test_is_the_next_board_else_the_one_before(
        self, ids: list[int], archived: int, after: int | None
    ) -> None:
        assert board_after(ids, archived) == after

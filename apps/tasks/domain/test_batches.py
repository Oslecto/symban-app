import pytest

from apps.tasks.domain.batches import (
    MAX_TASK_BATCH,
    BatchResult,
    TaskIdBatch,
    batch_result_from_json,
    batch_result_json,
    single_board,
)
from apps.tasks.domain.exceptions import (
    InvalidTaskBatch,
    TasksArchived,
    TasksNotFound,
    TasksOnSeveralBoards,
)


@pytest.mark.unit
class TestTaskIdBatch:
    def test_keeps_the_ids_in_the_order_given(self) -> None:
        assert TaskIdBatch((3, 1, 2)).ids == (3, 1, 2)

    def test_takes_up_to_the_limit(self) -> None:
        ids = tuple(range(1, MAX_TASK_BATCH + 1))

        assert TaskIdBatch(ids).ids == ids

    @pytest.mark.parametrize(
        "ids", [(), tuple(range(1, MAX_TASK_BATCH + 2)), (1, 2, 1)], ids=["empty", "51", "repeated"]
    )
    def test_refuses_an_empty_too_long_or_repeated_list(self, ids: tuple[int, ...]) -> None:
        with pytest.raises(InvalidTaskBatch, match=r"^Give 1 to 50 distinct task ids\.$"):
            TaskIdBatch(ids)

    def test_the_limit_is_50(self) -> None:
        assert MAX_TASK_BATCH == 50


@pytest.mark.unit
class TestSingleBoard:
    def test_the_board_of_every_task(self) -> None:
        assert single_board(TaskIdBatch((1, 2)), {1: 7, 2: 7}) == 7

    def test_names_every_id_not_found_in_the_order_given(self) -> None:
        with pytest.raises(TasksNotFound, match=r"^Tasks not found: 12, 99\.$"):
            single_board(TaskIdBatch((12, 1, 99)), {1: 7})

    def test_names_the_ids_on_each_board(self) -> None:
        with pytest.raises(
            TasksOnSeveralBoards,
            match=r"^Tasks of several boards \(board_id 7: 1, 3; board_id 8: 2\)\. "
            r"Give tasks of one board\.$",
        ):
            single_board(TaskIdBatch((1, 2, 3)), {1: 7, 2: 8, 3: 7})


@pytest.mark.unit
class TestTasksArchived:
    def test_names_the_ids(self) -> None:
        assert str(TasksArchived((7, 8))) == "Archived tasks: 7, 8. Restore them first."


@pytest.mark.unit
class TestBatchResultJson:
    def test_round_trips(self) -> None:
        result = BatchResult(
            task_ids=(3, 1), comment_ids=((3, 40), (1, 41)), cascaded_task_ids=(5,)
        )

        assert batch_result_from_json(batch_result_json(result)) == result

    def test_is_plain_json(self) -> None:
        result = BatchResult(task_ids=(3,), comment_ids=((3, 40),), cascaded_task_ids=())

        assert batch_result_json(result) == {
            "task_ids": [3],
            "comment_ids": [[3, 40]],
            "cascaded_task_ids": [],
        }

    def test_comment_id_of_a_task(self) -> None:
        result = BatchResult(task_ids=(3, 1), comment_ids=((3, 40),), cascaded_task_ids=())

        assert (result.comment_id(3), result.comment_id(1)) == (40, None)

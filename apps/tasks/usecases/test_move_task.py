from dataclasses import dataclass

import pytest
from django.db import connection

from apps.agents.domain.actors import Actor
from apps.boards.domain.column_names import ColumnName
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import ColumnNameAmbiguous, ColumnNameNotFound, ColumnNotFound
from apps.boards.factories import ColumnFactory
from apps.boards.usecases import create_board, list_columns
from apps.integrations.factories import IntegrationFactory
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import InvalidTaskPosition, TaskNotFound
from apps.tasks.usecases import create_task, list_tasks, move_task
from apps.workspaces.factories import WorkspaceFactory, a_person

# No agent is assigned in these tests, so who moves triggers nothing; the
# trigger is covered in apps/dispatches/usecases/test_trigger_on_move.py.


@dataclass(frozen=True)
class Board:
    """A To do / Doing / Done board and the ids of its tasks, by title."""

    workspace_id: int
    id: int
    todo: int
    doing: int
    done: int
    tasks: dict[str, int]

    def layout(self) -> dict[int, list[tuple[str, int | None]]]:
        """Each column's (title, position) pairs, top to bottom."""
        return {
            column_id: [
                (t.title, t.position)
                for t in list_tasks.execute(self.workspace_id, self.id, column_id)
            ]
            for column_id in (self.todo, self.doing, self.done)
        }


def make_board(todo: list[str], doing: list[str]) -> Board:
    workspace_id = WorkspaceFactory.create().id
    board = create_board.execute(workspace_id, BoardData(name="Dev"))
    todo_column, doing_column, done_column = list_columns.execute(workspace_id, board.id)
    tasks = {
        title: create_task.execute(
            workspace_id, column_id, TaskData(title=title), actor=a_person()
        ).id
        for column_id, titles in ((todo_column.id, todo), (doing_column.id, doing))
        for title in titles
    }
    return Board(
        workspace_id, board.id, todo_column.id, doing_column.id, done_column.id, tasks=tasks
    )


def check_position_constraint() -> None:
    """The unique (column, position) constraint is deferred and the test
    transaction never commits: force the check the commit would do."""
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveTask:
    def test_moves_to_a_position_in_another_column(self) -> None:
        board = make_board(todo=["A", "B", "C"], doing=["X", "Y"])

        moved = move_task.execute(
            board.workspace_id, board.tasks["B"], board.doing, 1, actor=a_person()
        )

        check_position_constraint()
        assert (moved.column_id, moved.position) == (board.doing, 1)
        assert board.layout() == {
            board.todo: [("A", 0), ("C", 1)],
            board.doing: [("X", 0), ("B", 1), ("Y", 2)],
            board.done: [],
        }

    def test_without_a_position_moves_to_the_bottom(self) -> None:
        board = make_board(todo=["A", "B"], doing=["X"])

        move_task.execute(board.workspace_id, board.tasks["A"], board.done, None, actor=a_person())
        move_task.execute(board.workspace_id, board.tasks["X"], board.done, actor=a_person())

        assert board.layout() == {
            board.todo: [("B", 0)],
            board.doing: [],
            board.done: [("A", 0), ("X", 1)],
        }

    def test_reorders_within_a_column_down_and_up(self) -> None:
        board = make_board(todo=["A", "B", "C", "D"], doing=[])

        move_task.execute(board.workspace_id, board.tasks["A"], board.todo, 2, actor=a_person())
        assert board.layout()[board.todo] == [("B", 0), ("C", 1), ("A", 2), ("D", 3)]

        move_task.execute(board.workspace_id, board.tasks["D"], board.todo, 0, actor=a_person())
        check_position_constraint()
        assert board.layout()[board.todo] == [("D", 0), ("B", 1), ("C", 2), ("A", 3)]

    def test_a_position_past_the_end_lands_at_the_bottom(self) -> None:
        board = make_board(todo=["A", "B"], doing=["X"])

        moved = move_task.execute(
            board.workspace_id, board.tasks["A"], board.todo, 99, actor=a_person()
        )

        assert moved.position == 1
        assert board.layout()[board.todo] == [("B", 0), ("A", 1)]

    def test_rejects_a_column_of_another_board_without_moving(self) -> None:
        # Same workspace, other board: a task never leaves its board.
        board = make_board(todo=["A"], doing=[])
        ops = create_board.execute(board.workspace_id, BoardData(name="Ops"))
        elsewhere = list_columns.execute(board.workspace_id, ops.id)[0]

        with pytest.raises(ColumnNotFound, match=r"^Column not found\.$"):
            move_task.execute(
                board.workspace_id, board.tasks["A"], elsewhere.id, 0, actor=a_person()
            )

        assert board.layout()[board.todo] == [("A", 0)]

    def test_hides_a_task_of_another_workspace_like_a_missing_one(self) -> None:
        board = make_board(todo=["A"], doing=[])
        stranger = WorkspaceFactory.create().id

        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            move_task.execute(stranger, board.tasks["A"], board.doing, 0, actor=a_person())

        assert board.layout()[board.todo] == [("A", 0)]

    def test_rejects_a_negative_position_without_moving(self) -> None:
        board = make_board(todo=["A", "B"], doing=[])

        with pytest.raises(InvalidTaskPosition):
            move_task.execute(
                board.workspace_id, board.tasks["B"], board.doing, -1, actor=a_person()
            )

        assert board.layout()[board.todo] == [("A", 0), ("B", 1)]


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveTaskReplay:
    def test_replay_ends_in_the_same_state(self) -> None:
        # Mirror state (CLAUDE.md, "Idempotency"): the call says where the
        # task ends, so an agent repeating it lands it in the same place.
        board = make_board(todo=["A", "B", "C"], doing=["X"])

        first = move_task.execute(
            board.workspace_id, board.tasks["A"], board.doing, 0, actor=a_person()
        )
        after_first = board.layout()
        replay = move_task.execute(
            board.workspace_id, board.tasks["A"], board.doing, 0, actor=a_person()
        )

        check_position_constraint()
        assert (replay.column_id, replay.position) == (first.column_id, first.position)
        assert (
            board.layout()
            == after_first
            == {
                board.todo: [("B", 0), ("C", 1)],
                board.doing: [("A", 0), ("X", 1)],
                board.done: [],
            }
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveTaskActivity:
    def test_records_a_move_to_another_column(self) -> None:
        board = make_board(todo=["A"], doing=[])
        mover = a_person()

        move_task.execute(board.workspace_id, board.tasks["A"], board.done, actor=mover)

        assert timeline(board.tasks["A"])[1:] == [
            (
                "moved",
                mover,
                "",
                {
                    "from_column": {"id": board.todo, "name": "To do"},
                    "to_column": {"id": board.done, "name": "Done"},
                },
            )
        ]

    def test_an_integration_is_the_author_of_its_move(self) -> None:
        # K134.2: closing or reopening a grouped task is the integration's move.
        board = make_board(todo=["A"], doing=[])
        integration = IntegrationFactory.create(board_id=board.id, column_id=board.todo)
        sentry = Actor.integration(integration.pk)

        move_task.execute(board.workspace_id, board.tasks["A"], board.done, actor=sentry)

        assert timeline(board.tasks["A"])[1][:2] == ("moved", sentry)

    def test_replay_records_one_move(self) -> None:
        board = make_board(todo=["A"], doing=[])

        for _ in range(2):
            move_task.execute(board.workspace_id, board.tasks["A"], board.doing, actor=a_person())

        assert [entry[0] for entry in timeline(board.tasks["A"])] == ["created", "moved"]

    def test_a_reorder_inside_the_column_is_not_history(self) -> None:
        board = make_board(todo=["A", "B"], doing=[])

        move_task.execute(board.workspace_id, board.tasks["A"], board.todo, 1, actor=a_person())

        assert [entry[0] for entry in timeline(board.tasks["A"])] == ["created"]


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveTaskByColumnName:
    """K71: an agent names the column instead of guessing its id."""

    def test_moves_to_the_column_with_that_name_ignoring_case_and_spaces(self) -> None:
        board = make_board(todo=["A"], doing=["X"])

        moved = move_task.execute(
            board.workspace_id, board.tasks["A"], ColumnName("  DOING "), 0, actor=a_person()
        )

        assert (moved.column_id, moved.position) == (board.doing, 0)
        assert board.layout()[board.doing] == [("A", 0), ("X", 1)]

    def test_an_unknown_name_lists_the_columns_and_changes_nothing(self) -> None:
        board = make_board(todo=["A"], doing=[])

        with pytest.raises(ColumnNameNotFound) as raised:
            move_task.execute(
                board.workspace_id, board.tasks["A"], ColumnName("Do"), actor=a_person()
            )

        assert str(raised.value) == (
            f'Column "Do" not found on board "Dev". Columns: To do ({board.todo}), '
            f"Doing ({board.doing}), Done ({board.done})."
        )
        assert board.layout()[board.todo] == [("A", 0)]
        assert [entry[0] for entry in timeline(board.tasks["A"])] == ["created"]

    def test_a_name_on_two_columns_is_ambiguous(self) -> None:
        board = make_board(todo=["A"], doing=[])
        twin = ColumnFactory.create(board_id=board.id, name="Doing", position=3)

        with pytest.raises(ColumnNameAmbiguous, match=rf"Doing \({twin.pk}\)"):
            move_task.execute(
                board.workspace_id, board.tasks["A"], ColumnName("doing"), actor=a_person()
            )

        assert board.layout()[board.todo] == [("A", 0)]

    def test_replay_by_name_lands_in_the_same_place_with_one_entry(self) -> None:
        board = make_board(todo=["A"], doing=["X"])

        for _ in range(2):
            move_task.execute(
                board.workspace_id, board.tasks["A"], ColumnName("Doing"), 0, actor=a_person()
            )

        assert board.layout()[board.doing] == [("A", 0), ("X", 1)]
        assert [entry[0] for entry in timeline(board.tasks["A"])] == ["created", "moved"]

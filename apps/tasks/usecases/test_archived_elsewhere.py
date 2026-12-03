"""How the rest of the board treats an archived task (#20): hidden from the
board, list_tasks (unless asked for) and the waiting counter; not movable;
carried along when its column is removed."""

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import check_deferred_constraints, new_board
from apps.boards.domain.exceptions import ColumnHasTasks
from apps.boards.usecases import remove_column
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import TaskArchived
from apps.tasks.usecases import (
    archive_task,
    create_task,
    list_task_cards,
    list_tasks,
    list_waiting,
    move_task,
    request_approval,
)
from apps.workspaces.factories import a_person


def _tasks(workspace_id: int, column_id: int, *titles: str) -> list[int]:
    return [
        create_task.execute(workspace_id, column_id, TaskData(title=t), actor=a_person()).id
        for t in titles
    ]


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedTasksAreHidden:
    def test_list_tasks_hides_them_unless_asked(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board()
        a, b = _tasks(workspace_id, todo, "A", "B")
        (c,) = _tasks(workspace_id, doing, "C")
        archive_task.execute(workspace_id, a, actor=a_person())

        hidden = list_tasks.execute(workspace_id, board_id)
        shown = list_tasks.execute(workspace_id, board_id, include_archived=True)
        in_todo = list_tasks.execute(workspace_id, board_id, todo, include_archived=True)

        assert [t.id for t in hidden] == [b, c]
        # Each column's archived tasks come after its others.
        assert [(t.id, t.position) for t in shown] == [(b, 0), (a, None), (c, 0)]
        assert [t.id for t in in_todo] == [b, a]

    def test_the_board_cards_leave_them_out(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        a, b = _tasks(workspace_id, todo, "A", "B")
        archive_task.execute(workspace_id, a, actor=a_person())

        assert [card.id for card in list_task_cards.execute(workspace_id, board_id)] == [b]

    def test_the_waiting_counter_leaves_them_out(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        a, b = _tasks(workspace_id, todo, "A", "B")
        agent = AgentFactory.create(workspace_id=workspace_id)
        for task_id in (a, b):
            request_approval.execute(
                Actor.agent(agent.id), workspace_id, task_id, "Ship it?", None, f"evt-{task_id}"
            )

        archive_task.execute(workspace_id, a, actor=a_person())

        waiting = list_waiting.execute(workspace_id, within=None)
        assert [w.task_id for w in waiting.tasks] == [b]
        assert waiting.count_by_board == {board_id: 1}


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedTasksStayOutOfTheOrder:
    def test_an_archived_task_cannot_be_moved(self) -> None:
        workspace_id, _, (todo, doing, _) = new_board()
        (a,) = _tasks(workspace_id, todo, "A")
        archive_task.execute(workspace_id, a, actor=a_person())

        with pytest.raises(TaskArchived, match=r"^This task is archived\. Restore it first\.$"):
            move_task.execute(workspace_id, a, doing, actor=a_person())

    def test_a_move_counts_only_the_cards_on_the_board(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board()
        archived, _ = _tasks(workspace_id, doing, "Old", "Kept")
        archive_task.execute(workspace_id, archived, actor=a_person())
        (moving,) = _tasks(workspace_id, todo, "New")

        moved = move_task.execute(workspace_id, moving, doing, 99, actor=a_person())

        check_deferred_constraints()
        assert moved.position == 1
        assert [
            (t.title, t.position) for t in list_tasks.execute(workspace_id, board_id, doing)
        ] == [
            ("Kept", 0),
            ("New", 1),
        ]

    def test_removing_a_column_carries_its_archived_tasks(self) -> None:
        workspace_id, board_id, (_, doing, done) = new_board()
        (on_board,) = _tasks(workspace_id, done, "Shipped")
        archived, active = _tasks(workspace_id, doing, "Old", "Live")
        archive_task.execute(workspace_id, archived, actor=a_person())

        removed = remove_column.execute(workspace_id, doing, done, actor=a_person())

        check_deferred_constraints()
        assert removed.moved_task_ids == (active, archived)
        shown = list_tasks.execute(workspace_id, board_id, done, include_archived=True)
        assert [(t.id, t.position) for t in shown] == [(on_board, 0), (active, 1), (archived, None)]

    def test_a_column_holding_only_archived_tasks_needs_a_target(self) -> None:
        workspace_id, _, (_, doing, _) = new_board()
        (archived,) = _tasks(workspace_id, doing, "Old")
        archive_task.execute(workspace_id, archived, actor=a_person())

        with pytest.raises(ColumnHasTasks):
            remove_column.execute(workspace_id, doing, actor=a_person())

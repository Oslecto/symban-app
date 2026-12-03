from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.boards.domain.exceptions import BoardNotFound
from apps.tasks._filter_helpers import filter_board, more_stalled
from apps.tasks.domain.cards import CardAssignee
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import create_task, list_task_assignees
from apps.workspaces.factories import WorkspaceFactory, a_person


def _who(assignees: Sequence[CardAssignee]) -> list[tuple[str, int, AgentStatus]]:
    return [(a.actor.kind.value, a.actor.id, a.status) for a in assignees]


@pytest.mark.integration
@pytest.mark.django_db
class TestListTaskAssignees:
    def test_each_task_has_its_people_and_agents_with_their_status(self) -> None:
        board = filter_board()

        assignees = list_task_assignees.execute(board.workspace_id, board.board_id)

        assert _who(assignees[board.stopped]) == [
            ("agent", board.dev, AgentStatus.STOPPED),
            ("agent", board.reviewer, AgentStatus.WORKING),
        ]
        assert _who(assignees[board.working]) == [("agent", board.dev, AgentStatus.WORKING)]
        assert _who(assignees[board.unassigned]) == [("person", board.person, AgentStatus.NONE)]
        assert [a.name for a in assignees[board.stopped]] == ["Dev", "Reviewer"]

    def test_a_task_without_assignees_is_left_out(self) -> None:
        board = filter_board()
        create_task.execute(
            board.workspace_id, board.column_ids[0], TaskData(title="Nobody"), actor=a_person()
        )

        assert set(list_task_assignees.execute(board.workspace_id, board.board_id)) == {
            board.stalled,
            board.working,
            board.stopped,
            board.waiting,
            board.unassigned,
        }

    def test_takes_the_same_queries_for_5_and_30_tasks(
        self, django_assert_num_queries: Callable[..., AbstractContextManager[object]]
    ) -> None:
        board = filter_board()
        with CaptureQueriesContext(connection) as few:
            list_task_assignees.execute(board.workspace_id, board.board_id)
        more_stalled(board, 25)

        with django_assert_num_queries(len(few)):
            many = list_task_assignees.execute(board.workspace_id, board.board_id)

        assert len(many) == 30

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        board = filter_board()

        with pytest.raises(BoardNotFound):
            list_task_assignees.execute(WorkspaceFactory.create().id, board.board_id)

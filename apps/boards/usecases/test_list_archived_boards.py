from datetime import datetime

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import ArchivedBoard, BoardData
from apps.boards.usecases import create_board, list_archived_boards, list_columns, update_board
from apps.tasks.factories import TaskFactory
from apps.workspaces.factories import UserFactory, WorkspaceFactory, a_person


def _archived_at(workspace_id: int, board_id: int) -> datetime:
    (board,) = [
        b for b in list_archived_boards.execute(workspace_id, within=None) if b.id == board_id
    ]
    return board.archived_at


@pytest.mark.integration
@pytest.mark.django_db
class TestListArchivedBoards:
    def test_lists_the_archived_boards_with_their_tasks_and_who_archived_them(self) -> None:
        workspace = WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Active"))
        board = create_board.execute(workspace.id, BoardData(name="Old"))
        todo = list_columns.execute(workspace.id, board.id)[0]
        TaskFactory.create_batch(2, column=todo)
        TaskFactory.create(column=todo, position=None, archived_at=timezone.now())
        ana = UserFactory.create(first_name="Ana", last_name="Lima")
        update_board.execute(workspace.id, board.id, archived=True, actor=Actor.person(ana.pk))

        assert list_archived_boards.execute(workspace.id, within=None) == [
            ArchivedBoard(
                id=board.id,
                name="Old",
                task_count=2,
                archived_at=_archived_at(workspace.id, board.id),
                archived_by="Ana Lima",
            )
        ]

    def test_names_the_agent_that_archived_a_board(self) -> None:
        workspace = WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Active"))
        board = create_board.execute(workspace.id, BoardData(name="Old"))
        bot = AgentFactory.create(workspace=workspace, board_id=board.id, name="Bot")
        update_board.execute(workspace.id, board.id, archived=True, actor=Actor.agent(bot.pk))

        (archived,) = list_archived_boards.execute(workspace.id, within=None)

        assert (archived.archived_by, archived.task_count) == ("Bot", 0)

    def test_leaves_the_archiver_blank_when_no_one_is_named(self) -> None:
        # A workspace token without as_agent archives with no actor.
        workspace = WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Active"))
        board = create_board.execute(workspace.id, BoardData(name="Old"))
        update_board.execute(workspace.id, board.id, archived=True)

        (archived,) = list_archived_boards.execute(workspace.id, within=None)

        assert archived.archived_by == ""

    def test_lists_the_newest_archived_first_and_only_this_workspace(self) -> None:
        workspace, theirs = WorkspaceFactory.create(), WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Active"))
        first = create_board.execute(workspace.id, BoardData(name="A first"))
        second = create_board.execute(workspace.id, BoardData(name="B second"))
        for board in (first, second):
            update_board.execute(workspace.id, board.id, archived=True, actor=a_person())
        create_board.execute(theirs.id, BoardData(name="Theirs"))
        other = create_board.execute(theirs.id, BoardData(name="Their old"))
        update_board.execute(theirs.id, other.id, archived=True, actor=a_person())

        names = [board.name for board in list_archived_boards.execute(workspace.id, within=None)]

        assert names == ["B second", "A first"]

    def test_lists_only_the_boards_within(self) -> None:
        """K395.4: a page lists the boards the person opens."""
        workspace = WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Active"))
        first = create_board.execute(workspace.id, BoardData(name="A first"))
        second = create_board.execute(workspace.id, BoardData(name="B second"))
        for board in (first, second):
            update_board.execute(workspace.id, board.id, archived=True, actor=a_person())

        boards = list_archived_boards.execute(workspace.id, within={first.id})

        assert [board.name for board in boards] == ["A first"]

import pytest

from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_boards, update_board
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListBoards:
    def test_sees_only_the_boards_of_its_workspace(self) -> None:
        mine, theirs = WorkspaceFactory.create(), WorkspaceFactory.create()
        create_board.execute(mine.id, BoardData(name="Sales"))
        create_board.execute(mine.id, BoardData(name="Dev"))
        create_board.execute(theirs.id, BoardData(name="Marketing"))

        assert [board.name for board in list_boards.execute(mine.id, within=None)] == [
            "Dev",
            "Sales",
        ]
        assert [board.name for board in list_boards.execute(theirs.id, within=None)] == [
            "Marketing"
        ]

    def test_is_empty_for_a_workspace_without_boards(self) -> None:
        assert list_boards.execute(WorkspaceFactory.create().id, within=None) == []

    def test_filters_by_name_ignoring_case(self) -> None:
        workspace = WorkspaceFactory.create()
        for name in ("Sales", "Presales", "Dev"):
            create_board.execute(workspace.id, BoardData(name=name))
        create_board.execute(WorkspaceFactory.create().id, BoardData(name="Their sales"))

        boards = list_boards.execute(workspace.id, name_contains="SALES", within=None)

        assert [board.name for board in boards] == ["Presales", "Sales"]

    def test_leaves_archived_boards_out(self) -> None:
        # K157.5: the switcher, the home and the agents' tabs show active
        # boards only.
        workspace = WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Sales"))
        old = create_board.execute(workspace.id, BoardData(name="Old"))
        update_board.execute(workspace.id, old.id, archived=True, actor=a_person())

        assert [board.name for board in list_boards.execute(workspace.id, within=None)] == ["Sales"]

    def test_lists_only_the_archived_boards_when_asked(self) -> None:
        # K157.6: what list_boards archived=true answers.
        workspace = WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Sales"))
        for name in ("Old", "Older"):
            board = create_board.execute(workspace.id, BoardData(name=name))
            update_board.execute(workspace.id, board.id, archived=True, actor=a_person())

        boards = list_boards.execute(workspace.id, archived=True, within=None)

        assert [board.name for board in boards] == ["Old", "Older"]

    def test_within_keeps_only_the_boards_the_caller_reaches(self) -> None:
        # K395.2: an MCP credential lists only the boards it reaches.
        workspace = WorkspaceFactory.create()
        sales = create_board.execute(workspace.id, BoardData(name="Sales"))
        create_board.execute(workspace.id, BoardData(name="Dev"))

        boards = list_boards.execute(workspace.id, within={sales.id})

        assert [board.name for board in boards] == ["Sales"]

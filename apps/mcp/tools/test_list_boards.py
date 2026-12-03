import pytest

from apps.agents.domain.credentials import AuthContext
from apps.boards._access_helpers import squad, team
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, set_board_visibility, update_board
from apps.mcp._mcp_helpers import workspace_session
from apps.mcp.agent import McpSession
from apps.mcp.schema import validate_arguments
from apps.mcp.tools import list_boards
from apps.workspaces.factories import WorkspaceFactory, a_person


def _workspace_board(pk: int, name: str, *, archived: bool) -> dict[str, object]:
    """A workspace board as a workspace token with nobody in it sees it."""
    return {
        "id": pk,
        "name": name,
        "archived": archived,
        "visibility": "workspace",
        "team": None,
        "people_count": 0,
        "your_access": "workspace",
    }


@pytest.mark.integration
@pytest.mark.django_db
class TestListBoards:
    def test_lists_only_the_boards_of_the_agent_workspace(self) -> None:
        mine, theirs = WorkspaceFactory.create(), WorkspaceFactory.create()
        sales = create_board.execute(mine.id, BoardData(name="Sales"))
        dev = create_board.execute(mine.id, BoardData(name="Dev"))
        create_board.execute(theirs.id, BoardData(name="Their secret board"))

        result = list_boards.TOOL.handler(workspace_session(mine.id), {})

        assert result == {
            "boards": [
                _workspace_board(dev.id, "Dev", archived=False),
                _workspace_board(sales.id, "Sales", archived=False),
            ]
        }

    def test_is_empty_for_a_workspace_without_boards(self) -> None:
        agent = workspace_session(WorkspaceFactory.create().id)

        assert list_boards.TOOL.handler(agent, {}) == {"boards": []}

    def test_leaves_archived_boards_out_unless_asked_for_them(self) -> None:
        # K157.6: no filter = active boards only; archived: true = only the
        # archived ones.
        workspace = WorkspaceFactory.create()
        sales = create_board.execute(workspace.id, BoardData(name="Sales"))
        old = create_board.execute(workspace.id, BoardData(name="Old"))
        update_board.execute(workspace.id, old.id, archived=True, actor=a_person())
        agent = workspace_session(workspace.id)

        active = list_boards.TOOL.handler(agent, {})
        explicit = list_boards.TOOL.handler(agent, {"archived": False})
        archived = list_boards.TOOL.handler(agent, {"archived": True})

        assert (
            active == explicit == {"boards": [_workspace_board(sales.id, "Sales", archived=False)]}
        )
        assert archived == {"boards": [_workspace_board(old.id, "Old", archived=True)]}

    def test_says_who_opens_a_board_and_why_the_person_behind_the_token_does(self) -> None:
        # K403: the same rows as the "Boards" area, through list_board_rows.
        t = team(BoardVisibility.PRIVATE)
        growth = squad(t)
        set_board_visibility.execute(
            t.workspace_id,
            t.board_id,
            BoardVisibility.TEAM,
            actor=t.as_(t.owner),
            team_id=growth.team_id,
        )
        auth = AuthContext.for_workspace_token(t.workspace_id, 5, person_id=growth.teammate)

        result = list_boards.TOOL.handler(McpSession(auth), {})

        assert result == {
            "boards": [
                {
                    "id": t.board_id,
                    "name": "Plans",
                    "archived": False,
                    "visibility": "team",
                    "team": {"id": growth.team_id, "name": "Growth"},
                    "people_count": 3,
                    "your_access": "team_member",
                }
            ]
        }

    def test_takes_archived_as_a_boolean(self) -> None:
        validate_arguments(list_boards.TOOL.input_schema, {"archived": True})

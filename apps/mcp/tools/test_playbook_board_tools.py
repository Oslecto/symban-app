"""K57.2: the playbook tools take an optional board_id and name the board
in their answer. Without it: the board of an agent token's own agent, or
the first board for a workspace token, so calls from before K57 keep
reading and writing the playbook they always did."""

import pytest

from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.mcp._mcp_helpers import agent_session, workspace_session
from apps.mcp.tools import get_playbook, list_playbook_revisions, revert_playbook, update_playbook
from apps.mcp.tools.base import ToolError
from apps.playbooks._playbook_helpers import revision_count
from apps.playbooks.usecases import get_playbook as read_playbook
from apps.playbooks.usecases import update_playbook as save_playbook
from apps.workspaces.factories import WorkspaceFactory, a_person


class _World:
    """Board "Kanban IA" (oldest, agent Claude) and board "Security"
    (agent Scanner), each with its own playbook."""

    def __init__(self) -> None:
        self.claude = AgentFactory.create(name="Claude")
        self.workspace_id = self.claude.workspace_id
        self.kanban = self.claude.board
        self.security = BoardFactory.create(workspace_id=self.workspace_id, name="Security")
        self.scanner = AgentFactory.create(name="Scanner", board=self.security)
        save_playbook.execute(self.workspace_id, "kanban v1", actor=a_person())
        for text in ("security v1", "security v2"):
            save_playbook.execute(
                self.workspace_id, text, actor=a_person(), board_id=self.security.id
            )

    def board(self, which: str) -> dict[str, object]:
        board = self.kanban if which == "kanban" else self.security
        return {"id": board.id, "name": board.name}

    def version(self, board_id: int) -> int:
        current = read_playbook.execute(self.workspace_id, board_id=board_id)
        return 0 if current is None else current.version


@pytest.fixture
def world(db: None) -> _World:
    return _World()


@pytest.mark.integration
@pytest.mark.django_db
class TestGetPlaybookPerBoard:
    def test_an_agent_token_without_board_id_reads_its_agent_board(self, world: _World) -> None:
        mine = get_playbook.TOOL.handler(agent_session(world.claude), {})
        scanner = get_playbook.TOOL.handler(agent_session(world.scanner), {})

        assert (mine["content"], mine["board"]) == ("kanban v1", world.board("kanban"))
        assert (scanner["content"], scanner["board"]) == ("security v2", world.board("security"))

    def test_a_workspace_token_without_board_id_reads_the_first_board(self, world: _World) -> None:
        result = get_playbook.TOOL.handler(workspace_session(world.workspace_id), {})

        assert (result["content"], result["board"]) == ("kanban v1", world.board("kanban"))

    def test_board_id_reads_that_board_and_its_versions(self, world: _World) -> None:
        # A workspace token: an agent token reaches only its agent's board
        # (K395, decision 8).
        session = workspace_session(world.workspace_id)

        current = get_playbook.TOOL.handler(session, {"board_id": world.security.id})
        older = get_playbook.TOOL.handler(session, {"board_id": world.security.id, "version": 1})

        assert (current["version"], current["board"]) == (2, world.board("security"))
        assert (older["version"], older["content"]) == (1, "security v1")

    def test_a_board_of_another_workspace_is_a_tool_error(self, world: _World) -> None:
        foreign = BoardFactory.create()

        with pytest.raises(ToolError, match=rf"^Board {foreign.id} not found in this workspace\.$"):
            get_playbook.TOOL.handler(agent_session(world.claude), {"board_id": foreign.id})

    def test_a_workspace_without_boards_reads_version_0_and_no_board(self) -> None:
        workspace = WorkspaceFactory.create()

        result = get_playbook.TOOL.handler(workspace_session(workspace.pk), {})

        assert (result["version"], result["content"], result["board"]) == (0, "", None)


@pytest.mark.integration
@pytest.mark.django_db
class TestListPlaybookRevisionsPerBoard:
    def test_lists_the_default_board_or_the_one_asked_for(self, world: _World) -> None:
        session = workspace_session(world.workspace_id)

        default = list_playbook_revisions.TOOL.handler(session, {})
        security = list_playbook_revisions.TOOL.handler(session, {"board_id": world.security.id})

        assert [r["version"] for r in default["revisions"]] == [1]
        assert default["board"] == world.board("kanban")
        assert [r["version"] for r in security["revisions"]] == [2, 1]
        assert security["board"] == world.board("security")

    def test_a_workspace_without_boards_lists_nothing(self) -> None:
        workspace = WorkspaceFactory.create()

        result = list_playbook_revisions.TOOL.handler(workspace_session(workspace.pk), {})

        assert result == {"revisions": [], "board": None}


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdatePlaybookPerBoard:
    def test_without_board_id_writes_the_token_agent_board_not_the_as_agent_board(
        self, world: _World
    ) -> None:
        # A Claude token acting as Scanner: the default stays the token's
        # board, as get_playbook reads it, so a read then a write agree.
        # Scanner is not of that board, so the write is refused (K57.4).
        auth = AuthContext.for_agent_token(world.workspace_id, 1, world.claude.pk)

        with pytest.raises(ToolError, match=f"not to board_id={world.kanban.id},"):
            update_playbook.TOOL.handler(
                world.scanner, auth, {"content": "kanban v2", "base_version": 1, "event_id": "e1"}
            )

        assert (world.version(world.kanban.id), world.version(world.security.id)) == (1, 2)

    def test_without_board_id_an_agent_of_the_token_board_writes_it(self, world: _World) -> None:
        auth = AuthContext.for_agent_token(world.workspace_id, 1, world.claude.pk)

        result = update_playbook.TOOL.handler(
            world.claude, auth, {"content": "kanban v2", "base_version": 1, "event_id": "e1"}
        )

        assert (result["version"], result["board"]) == (2, world.board("kanban"))
        assert (world.version(world.kanban.id), world.version(world.security.id)) == (2, 2)

    def test_board_id_writes_that_board_only(self, world: _World) -> None:
        auth = AuthContext.for_workspace_token(world.workspace_id, 1)

        result = update_playbook.TOOL.handler(
            world.scanner,
            auth,
            {"content": "security v3", "board_id": world.security.id, "event_id": "e1"},
        )

        assert (result["version"], result["board"]) == (3, world.board("security"))
        assert (world.version(world.kanban.id), world.version(world.security.id)) == (1, 3)

    def test_replay_on_a_board_is_one_version(self, world: _World) -> None:
        auth = AuthContext.for_workspace_token(world.workspace_id, 1)
        arguments = {"content": "security v3", "board_id": world.security.id, "event_id": "e1"}
        before = revision_count()

        first = update_playbook.TOOL.handler(world.scanner, auth, arguments)
        replayed = update_playbook.TOOL.handler(world.scanner, auth, arguments)

        assert replayed == first
        assert revision_count() == before + 1

    def test_a_board_of_another_workspace_is_a_tool_error_and_saves_nothing(
        self, world: _World
    ) -> None:
        auth = AuthContext.for_workspace_token(world.workspace_id, 1)
        foreign = BoardFactory.create()
        before = revision_count()

        with pytest.raises(ToolError, match="not found in this workspace"):
            update_playbook.TOOL.handler(
                world.claude, auth, {"content": "x", "board_id": foreign.id, "event_id": "e1"}
            )

        assert revision_count() == before


@pytest.mark.integration
@pytest.mark.django_db
class TestRevertPlaybookPerBoard:
    def test_board_id_restores_on_that_board(self, world: _World) -> None:
        auth = AuthContext.for_workspace_token(world.workspace_id, 1)

        result = revert_playbook.TOOL.handler(
            world.scanner, auth, {"to_version": 1, "board_id": world.security.id, "event_id": "e1"}
        )

        assert (result["version"], result["reverted_from_version"]) == (3, 1)
        assert result["board"] == world.board("security")
        assert world.version(world.kanban.id) == 1

    def test_without_board_id_restores_on_the_token_agent_board(self, world: _World) -> None:
        auth = AuthContext.for_agent_token(world.workspace_id, 1, world.scanner.pk)

        result = revert_playbook.TOOL.handler(
            world.scanner, auth, {"to_version": 1, "event_id": "e1"}
        )

        assert result["board"] == world.board("security")
        assert world.version(world.security.id) == 3

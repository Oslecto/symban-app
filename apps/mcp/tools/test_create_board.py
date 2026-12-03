import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.agents.usecases import check_reach, issue_workspace_token
from apps.boards.domain.access import BoardVisibility
from apps.boards.usecases import get_board_access, list_boards, list_columns
from apps.mcp._mcp_helpers import agent_session
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import create_board
from apps.mcp.tools.base import ToolError
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory

ARGUMENTS = {"name": "Pipeline", "template": "prospecting", "event_id": "evt-1"}


def _as(agent: AuthenticatedAgent, role: Role = Role.MEMBER) -> AuthContext:
    """The credential a workspace write's handler also gets (K65): an OAuth
    connection of a person of the agent's workspace, who becomes the new
    board's creator and member (K395.7)."""
    person = MembershipFactory.create(workspace_id=agent.workspace_id, role=role).user
    return AuthContext.for_oauth(agent.workspace_id, 1, person_id=person.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoard:
    def test_creates_the_board_with_the_template_columns_in_the_agents_workspace(self) -> None:
        agent = AgentFactory.create()

        result = create_board.TOOL.handler(agent, _as(agent), ARGUMENTS)

        # The agent's own board (K57.1) is "Board <n>"; only one "Pipeline".
        (board,) = list_boards.execute(agent.workspace_id, "Pipeline", within=None)
        columns = list_columns.execute(agent.workspace_id, board.id)
        assert result == {
            "board": {
                "id": board.id,
                "name": "Pipeline",
                "key_prefix": "P",
                "columns": [
                    {"id": c.id, "name": c.name, "position": c.position, "is_trigger": False}
                    for c in columns
                ],
            }
        }
        assert [c.name for c in columns] == ["Lead", "Contacted", "Meeting", "Proposal", "Won/Lost"]

    def test_replay_with_the_same_event_id_returns_the_same_board(self) -> None:
        agent = AgentFactory.create()
        auth = _as(agent)

        first = create_board.TOOL.handler(agent, auth, ARGUMENTS)
        second = create_board.TOOL.handler(agent, auth, ARGUMENTS)

        assert second == first
        (board,) = list_boards.execute(agent.workspace_id, "Pipeline", within=None)
        assert _members(auth, board.id) == [auth.person_id]

    def test_a_taken_name_is_a_tool_error(self) -> None:
        agent = AgentFactory.create()
        create_board.TOOL.handler(agent, _as(agent), ARGUMENTS)

        with pytest.raises(ToolError, match="already exists in this workspace"):
            create_board.TOOL.handler(agent, _as(agent), {**ARGUMENTS, "event_id": "evt-2"})

    def test_takes_a_key_prefix(self) -> None:
        agent = AgentFactory.create()

        result = create_board.TOOL.handler(agent, _as(agent), {**ARGUMENTS, "key_prefix": "sdr"})

        assert result["board"]["key_prefix"] == "SDR"

    def test_an_invalid_key_prefix_is_a_tool_error_and_creates_nothing(self) -> None:
        agent = AgentFactory.create()

        with pytest.raises(ToolError, match=r"^Card key prefix must be 1 to 5 letters A.Z\.$"):
            create_board.TOOL.handler(agent, _as(agent), {**ARGUMENTS, "key_prefix": "PIPELINE"})

        assert list_boards.execute(agent.workspace_id, "Pipeline", within=None) == []

    def test_replay_with_another_key_prefix_returns_the_first_board(self) -> None:
        agent = AgentFactory.create()
        auth = _as(agent)

        first = create_board.TOOL.handler(agent, auth, {**ARGUMENTS, "key_prefix": "PIPE"})
        second = create_board.TOOL.handler(agent, auth, {**ARGUMENTS, "key_prefix": "X"})

        assert second == first
        assert first["board"]["key_prefix"] == "PIPE"

    def test_the_board_opens_to_the_workspace_with_the_connections_person_as_creator(
        self,
    ) -> None:
        # K452: the workspace by default, as on the page; it was private (K395.7).
        agent = AgentFactory.create()
        auth = _as(agent)
        other = _as(agent)

        board_id = create_board.TOOL.handler(agent, auth, ARGUMENTS)["board"]["id"]

        (board,) = list_boards.execute(agent.workspace_id, "Pipeline", within=None)
        assert (board.visibility, board.created_by_id) == (
            BoardVisibility.WORKSPACE,
            auth.person_id,
        )
        assert _members(auth, board_id) == [auth.person_id]
        assert _reaches(other, board_id)

    def test_a_workspace_token_without_an_agent_makes_its_person_the_member(self) -> None:
        membership = MembershipFactory.create()
        person, workspace_id = membership.user, membership.workspace_id
        token = issue_workspace_token.execute(workspace_id, "Claude", Actor.person(person.pk))
        auth = AuthContext.for_workspace_token(workspace_id, token.id, person_id=person.pk)

        first = create_board.TOOL.handler(None, auth, ARGUMENTS)
        second = create_board.TOOL.handler(None, auth, ARGUMENTS)

        assert second == first
        assert _members(auth, first["board"]["id"]) == [person.pk]

    def test_an_agent_token_is_refused_and_creates_nothing(self) -> None:
        agent = AgentFactory.create()

        with pytest.raises(
            ToolError, match=r"^Create the board on the page or from a person's connection\.$"
        ):
            create_board.TOOL.handler(agent, agent_session(agent).auth, ARGUMENTS)

        assert list_boards.execute(agent.workspace_id, "Pipeline", within=None) == []

    def test_a_connection_whose_person_left_is_refused_and_creates_nothing(self) -> None:
        agent = AgentFactory.create()
        membership = MembershipFactory.create(workspace_id=agent.workspace_id)
        auth = AuthContext.for_oauth(agent.workspace_id, 1, person_id=membership.user_id)
        membership.delete()

        with pytest.raises(ToolError, match="from a person's connection"):
            create_board.TOOL.handler(agent, auth, ARGUMENTS)

        assert list_boards.execute(agent.workspace_id, "Pipeline", within=None) == []

    def test_a_blank_event_id_is_a_tool_error(self) -> None:
        with pytest.raises(ToolError, match="event_id is required"):
            agent = AgentFactory.create()
            create_board.TOOL.handler(agent, _as(agent), {**ARGUMENTS, "event_id": "  "})


def _reaches(auth: AuthContext, board_id: int) -> bool:
    return board_id in check_reach.board_ids(auth.viewer)


def _members(auth: AuthContext, board_id: int) -> list[int]:
    assert auth.person_id is not None
    access = get_board_access.execute(auth.workspace_id, board_id, auth.person_id)
    return [person.id for person in access.members]


@pytest.mark.unit
class TestCreateBoardSchema:
    def test_offers_only_the_known_templates(self) -> None:
        with pytest.raises(InvalidArguments, match="'template' must be one of"):
            validate_arguments(
                create_board.TOOL.input_schema, {**ARGUMENTS, "template": "kanban", "as_agent": 1}
            )

    @pytest.mark.parametrize("missing", ["name", "template", "event_id"])
    def test_requires(self, missing: str) -> None:
        arguments = {name: value for name, value in ARGUMENTS.items() if name != missing}

        with pytest.raises(InvalidArguments, match=f"'{missing}' is required"):
            validate_arguments(create_board.TOOL.input_schema, arguments)

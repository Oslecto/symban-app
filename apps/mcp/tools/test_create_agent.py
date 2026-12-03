import json

import pytest
from django.test import Client

from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.entities import AgentCard
from apps.agents.factories import AgentFactory
from apps.agents.usecases import issue_workspace_token, list_agent_cards
from apps.boards.factories import BoardFactory
from apps.dispatches._routing_helpers import Workspace as RoutingWorkspace
from apps.mcp._mcp_helpers import agent_session, workspace_session
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import create_agent, list_agents
from apps.mcp.tools.base import JSONObject, ToolError
from apps.workspaces.factories import WorkspaceFactory, a_person

ARGUMENTS = {"name": "Reviewer", "color": "violet", "event_id": "evt-1"}


def _names(workspace_id: int) -> list[str]:
    return [card.name for card in list_agent_cards.execute(workspace_id)]


def _as(agent: AuthenticatedAgent) -> AuthContext:
    """The credential a workspace write's handler also gets (K65); with an
    agent acting, as here, only its workspace is read."""
    return agent_session(agent).auth


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateAgent:
    def test_creates_the_agent_in_the_callers_workspace(self) -> None:
        caller = AgentFactory.create(name="Coder")

        result = create_agent.TOOL.handler(caller, _as(caller), ARGUMENTS)

        listed = list_agents.TOOL.handler(workspace_session(caller.workspace_id), {})["agents"]
        (created,) = (a for a in listed if a["name"] == "Reviewer")
        assert result == {
            "agent": {
                "id": created["id"],
                "name": "Reviewer",
                "color": "violet",
                "board": created["board"],
            }
        }

    def test_creates_no_token_and_no_webhook(self) -> None:
        # Approval #6: the agent is usable at once (assignment, as_agent);
        # it connects through a workspace token (K64), not a token of its own.
        caller = AgentFactory.create(name="Coder")

        agent_id = create_agent.TOOL.handler(caller, _as(caller), ARGUMENTS)["agent"]["id"]

        (card,) = (c for c in list_agent_cards.execute(caller.workspace_id) if c.id == agent_id)
        assert card == AgentCard(
            id=agent_id,
            name="Reviewer",
            color="violet",
            token_prefix=None,
            token_last_used_at=None,
            webhook_url="",
            webhook_secret_prefix=None,
            has_webhook_authorization=False,
            board_id=caller.board_id,
            board_name=caller.board.name,
        )

    def test_normalizes_the_name_and_color_as_the_ui_does(self) -> None:
        caller = AgentFactory.create(name="Coder")

        result = create_agent.TOOL.handler(
            caller, _as(caller), {**ARGUMENTS, "name": "  Code   reviewer ", "color": "violet"}
        )

        assert result["agent"]["name"] == "Code reviewer"
        assert "Code reviewer" in _names(caller.workspace_id)

    def test_replay_with_the_same_event_id_returns_the_same_agent(self) -> None:
        caller = AgentFactory.create(name="Coder")

        first = create_agent.TOOL.handler(caller, _as(caller), ARGUMENTS)
        second = create_agent.TOOL.handler(caller, _as(caller), ARGUMENTS)

        assert second == first
        assert _names(caller.workspace_id) == ["Coder", "Reviewer"]

    def test_a_taken_name_is_a_tool_error_ignoring_case(self) -> None:
        caller = AgentFactory.create(name="Coder")

        with pytest.raises(
            ToolError, match=r"^An agent with this name already exists on this board\.$"
        ):
            create_agent.TOOL.handler(caller, _as(caller), {**ARGUMENTS, "name": "CODER"})

        assert _names(caller.workspace_id) == ["Coder"]

    def test_creates_on_the_as_agent_board_by_default(self) -> None:
        AgentFactory.create(name="Claude")
        security = BoardFactory.create(name="Security")
        scanner = AgentFactory.create(name="Scanner", board=security)

        result = create_agent.TOOL.handler(scanner, _as(scanner), ARGUMENTS)

        assert result["agent"]["board"] == {"id": security.id, "name": "Security"}

    def test_board_id_creates_on_that_board_even_with_a_taken_name_elsewhere(self) -> None:
        claude = AgentFactory.create(name="Claude")
        security = BoardFactory.create(workspace_id=claude.workspace_id, name="Security")

        result = create_agent.TOOL.handler(
            claude, _as(claude), {**ARGUMENTS, "name": "Claude", "board_id": security.id}
        )

        created = result["agent"]
        assert (created["name"], created["board"]) == (
            "Claude",
            {"id": security.id, "name": "Security"},
        )
        assert created["id"] != claude.id

    def test_a_board_of_another_workspace_is_a_tool_error(self) -> None:
        caller = AgentFactory.create(name="Coder")
        foreign = BoardFactory.create()

        with pytest.raises(ToolError, match=rf"^Board {foreign.id} not found in this workspace\.$"):
            create_agent.TOOL.handler(caller, _as(caller), {**ARGUMENTS, "board_id": foreign.id})

        assert _names(caller.workspace_id) == ["Coder"]

    def test_the_same_name_in_another_workspace_is_fine(self) -> None:
        AgentFactory.create(name="Reviewer")
        caller = AgentFactory.create(name="Coder")

        create_agent.TOOL.handler(caller, _as(caller), ARGUMENTS)

        assert _names(caller.workspace_id) == ["Coder", "Reviewer"]

    @pytest.mark.parametrize(
        ("name", "message"),
        [
            ("   ", r"^Agent name is required\.$"),
            ("x" * 41, r"^Agent name must be at most 40 characters\.$"),
            ("Claude\x00leak", r"^Agent name cannot contain control or invisible characters\.$"),
            ("Claude‮coder", r"^Agent name cannot contain control or invisible characters\.$"),
        ],
    )
    def test_an_invalid_name_is_a_tool_error(self, name: str, message: str) -> None:
        caller = AgentFactory.create(name="Coder")

        with pytest.raises(ToolError, match=message):
            create_agent.TOOL.handler(caller, _as(caller), {**ARGUMENTS, "name": name})

        assert _names(caller.workspace_id) == ["Coder"]

    def test_a_color_outside_the_palette_is_a_tool_error(self) -> None:
        # The schema's enum stops it at the edge; the domain is the backstop.
        caller = AgentFactory.create(name="Coder")

        with pytest.raises(ToolError, match=r"^Pick one of the agent colors\.$"):
            create_agent.TOOL.handler(caller, _as(caller), {**ARGUMENTS, "color": "#ff0000"})

    def test_a_blank_event_id_is_a_tool_error(self) -> None:
        caller = AgentFactory.create(name="Coder")

        with pytest.raises(ToolError, match=r"^event_id is required\.$"):
            create_agent.TOOL.handler(caller, _as(caller), {**ARGUMENTS, "event_id": "  "})

        assert _names(caller.workspace_id) == ["Coder"]


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateAgentPublishes:
    """The tool names its as_agent as the actor of `agent.created` (K31.5.2)."""

    def test_publishes_once_as_the_as_agent_even_when_replayed(self) -> None:
        ws = RoutingWorkspace()
        ws.turn(on=True)
        caller = AgentFactory.create(workspace_id=ws.id, name="Caller")

        first = create_agent.TOOL.handler(caller, _as(caller), ARGUMENTS)
        second = create_agent.TOOL.handler(caller, _as(caller), ARGUMENTS)

        assert second == first
        [row] = ws.rows()
        assert row.event == "agent.created"
        assert row.payload["change"]["subject"]["id"] == first["agent"]["id"]
        assert (row.payload["actor"]["kind"], row.payload["actor"]["id"]) == ("agent", caller.id)

    def test_the_manager_as_agent_is_not_sent_its_own_change(self) -> None:
        ws = RoutingWorkspace()
        ws.turn(on=True)

        create_agent.TOOL.handler(ws.manager, _as(ws.manager), ARGUMENTS)

        assert ws.rows() == []


def _call(client: Client, token: str, arguments: JSONObject) -> JSONObject:
    params = {"name": "create_agent", "arguments": arguments}
    response = client.post(
        "/mcp",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.content
    result: JSONObject = response.json()["result"]
    return result


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateAgentOverHttp:
    def test_a_nul_in_the_name_is_a_tool_error_not_a_crash(self, client: Client) -> None:
        caller = AgentFactory.create(name="Coder")
        token = issue_workspace_token.execute(caller.workspace_id, "Claude", a_person()).raw

        result = _call(
            client, token, {**ARGUMENTS, "name": "Claude\x00leak", "as_agent": caller.id}
        )

        message = "Agent name cannot contain control or invisible characters."
        assert result == {"content": [{"type": "text", "text": message}], "isError": True}
        assert _names(caller.workspace_id) == ["Coder"]

    def test_the_response_carries_no_credential(self, client: Client) -> None:
        caller = AgentFactory.create(name="Coder")
        token = issue_workspace_token.execute(caller.workspace_id, "Claude", a_person()).raw

        result = _call(client, token, {**ARGUMENTS, "as_agent": caller.id})

        assert result["isError"] is False
        agent = result["structuredContent"]["agent"]
        assert set(agent) == {"id", "name", "color", "board"}
        assert token not in json.dumps(result)

    def test_an_agent_of_another_workspace_creates_nothing_anywhere(self, client: Client) -> None:
        caller = AgentFactory.create(name="Coder")
        foreign = AgentFactory.create(workspace=WorkspaceFactory.create(), name="Auditor")
        token = issue_workspace_token.execute(caller.workspace_id, "Claude", a_person()).raw

        result = _call(client, token, {**ARGUMENTS, "as_agent": foreign.id})

        assert result["isError"] is True
        assert _names(caller.workspace_id) == ["Coder"]
        assert _names(foreign.workspace_id) == ["Auditor"]


@pytest.mark.unit
class TestCreateAgentSchema:
    def test_offers_only_the_palette_colors(self) -> None:
        with pytest.raises(InvalidArguments, match="'color' must be one of"):
            validate_arguments(
                create_agent.TOOL.input_schema, {**ARGUMENTS, "color": "teal", "as_agent": 1}
            )

    # K65: as_agent is optional here (test_optional_as_agent.py).
    @pytest.mark.parametrize("missing", ["name", "color", "event_id"])
    def test_requires(self, missing: str) -> None:
        arguments = {**ARGUMENTS, "as_agent": 1}
        del arguments[missing]

        with pytest.raises(InvalidArguments, match=f"'{missing}' is required"):
            validate_arguments(create_agent.TOOL.input_schema, arguments)

    def test_takes_no_token_or_webhook_argument(self) -> None:
        assert set(create_agent.TOOL.input_schema["properties"]) == {
            "name",
            "color",
            "event_id",
            "as_agent",
            "board_id",
        }

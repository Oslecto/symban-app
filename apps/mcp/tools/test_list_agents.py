import json

import pytest

from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent, get_agent
from apps.boards.factories import BoardFactory
from apps.mcp._mcp_helpers import workspace_session
from apps.mcp.tools import list_agents
from apps.mcp.tools.base import ToolError
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListAgents:
    def test_lists_only_the_agents_of_the_caller_workspace_by_name(self) -> None:
        mine, theirs = WorkspaceFactory.create(), WorkspaceFactory.create()
        reviewer = AgentFactory.create(workspace=mine, name="Reviewer")
        coder = AgentFactory.create(workspace=mine, name="Coder")
        AgentFactory.create(workspace=theirs, name="Auditor")

        result = list_agents.TOOL.handler(workspace_session(mine.id), {})

        board = {"id": coder.board_id, "name": coder.board.name}
        assert result == {
            "agents": [
                {
                    "id": coder.pk,
                    "name": "Coder",
                    "board": board,
                    "archived_at": None,
                    "image_url": None,
                },
                {
                    "id": reviewer.pk,
                    "name": "Reviewer",
                    "board": board,
                    "archived_at": None,
                    "image_url": None,
                },
            ]
        }

    def test_is_empty_for_a_workspace_without_agents(self) -> None:
        agent = workspace_session(WorkspaceFactory.create().id)

        assert list_agents.TOOL.handler(agent, {}) == {"agents": []}

    def test_never_reports_a_webhook_authorization(self) -> None:
        bearer = "Bearer grok-" + "t" * 32  # pragma: allowlist secret
        agent = AgentFactory.create(webhook_authorization=bearer)
        caller = workspace_session(agent.workspace_id)

        assert "grok-" not in json.dumps(list_agents.TOOL.handler(caller, {}))


@pytest.mark.integration
@pytest.mark.django_db
class TestListAgentsPerBoard:
    """K57.3: each agent names its board; board_id lists one board's."""

    def test_board_id_lists_only_that_board_agents(self) -> None:
        claude = AgentFactory.create(name="Claude")
        security = BoardFactory.create(workspace_id=claude.workspace_id, name="Security")
        copy = AgentFactory.create(name="Claude", board=security)
        caller = workspace_session(claude.workspace_id)

        everyone = list_agents.TOOL.handler(caller, {})
        on_security = list_agents.TOOL.handler(caller, {"board_id": security.id})

        assert [(a["id"], a["board"]["name"]) for a in everyone["agents"]] == [
            (claude.id, claude.board.name),
            (copy.id, "Security"),
        ]
        assert on_security == {
            "agents": [
                {
                    "id": copy.id,
                    "name": "Claude",
                    "board": {"id": security.id, "name": "Security"},
                    "archived_at": None,
                    "image_url": None,
                }
            ]
        }

    def test_a_board_of_another_workspace_is_a_tool_error(self) -> None:
        caller = workspace_session(AgentFactory.create().workspace_id)
        foreign = BoardFactory.create()

        with pytest.raises(ToolError, match=rf"^Board {foreign.id} not found in this workspace\.$"):
            list_agents.TOOL.handler(caller, {"board_id": foreign.id})


@pytest.mark.integration
@pytest.mark.django_db
class TestListAgentsArchived:
    """K109: archived agents leave the list, unless asked for."""

    def test_archived_agents_only_with_include_archived(self) -> None:
        coder = AgentFactory.create(name="Coder")
        AgentFactory.create(workspace_id=coder.workspace_id, name="Reviewer")
        archive_agent.execute(coder.workspace_id, coder.pk, actor=a_person())
        caller = workspace_session(coder.workspace_id)

        active = list_agents.TOOL.handler(caller, {})
        every = list_agents.TOOL.handler(caller, {"include_archived": True})

        assert [a["name"] for a in active["agents"]] == ["Reviewer"]
        archived_at = get_agent.execute(coder.pk).archived_at
        assert archived_at is not None
        assert [(a["name"], a["archived_at"]) for a in every["agents"]] == [
            ("Coder", archived_at.isoformat()),
            ("Reviewer", None),
        ]

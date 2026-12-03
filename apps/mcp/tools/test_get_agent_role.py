from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.get_agent_role import TOOL
from apps.playbooks.usecases import update_agent_role
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent


@pytest.fixture
def coder(db: None) -> "Agent":
    return AgentFactory.create(name="Coder")


def _scope(agent: "Agent") -> FakeAgent:
    return FakeAgent(workspace_id=agent.workspace_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestGetAgentRole:
    def test_an_agent_without_a_role_answers_version_0_and_the_limit(self, coder: "Agent") -> None:
        assert TOOL.handler(_scope(coder), {"agent_id": coder.pk}) == {
            "version": 0,
            "content": "",
            "max_length": 10000,
            "updated_at": None,
            "updated_by": None,
            "reverted_from_version": None,
            "agent": {"id": coder.pk, "name": "Coder"},
        }

    def test_answers_the_current_or_an_older_version(self, coder: "Agent") -> None:
        for text in ("v1", "v2"):
            update_agent_role.execute(coder.workspace_id, coder.pk, text, actor=a_person())

        current = TOOL.handler(_scope(coder), {"agent_id": coder.pk})
        older = TOOL.handler(_scope(coder), {"agent_id": coder.pk, "version": 1})

        assert (current["version"], current["content"], current["updated_by"]["kind"]) == (
            2,
            "v2",
            "person",
        )
        assert (older["version"], older["content"]) == (1, "v1")

    def test_an_agent_of_another_workspace_reads_like_an_unknown_one(self, coder: "Agent") -> None:
        foreign = AgentFactory.create()
        update_agent_role.execute(foreign.workspace_id, foreign.pk, "secret", actor=a_person())

        for agent_id in (foreign.pk, 999_999):
            with pytest.raises(ToolError) as error:
                TOOL.handler(_scope(coder), {"agent_id": agent_id})
            assert str(error.value) == (
                f"agent_id {agent_id} is not an agent of your workspace (list_agents)."
            )

    def test_a_missing_version_is_a_tool_error(self, coder: "Agent") -> None:
        with pytest.raises(ToolError, match=r"^Version 2 does not exist \(latest is 0\)\.$"):
            TOOL.handler(_scope(coder), {"agent_id": coder.pk, "version": 2})

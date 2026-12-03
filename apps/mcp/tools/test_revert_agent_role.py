from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.revert_agent_role import TOOL
from apps.playbooks._playbook_helpers import stored
from apps.playbooks.usecases import update_agent_role
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent


@pytest.fixture
def coder(db: None) -> "Agent":
    coder = AgentFactory.create(name="Coder")
    for text in ("v1", "v2"):
        update_agent_role.execute(coder.workspace_id, coder.pk, text, actor=a_person())
    return coder


@pytest.mark.integration
@pytest.mark.django_db
class TestRevertAgentRole:
    def test_restores_an_old_version_as_a_new_one_by_the_agent(self, coder: "Agent") -> None:
        result = TOOL.handler(
            coder, {"agent_id": coder.pk, "to_version": 1, "base_version": 2, "event_id": "r1"}
        )

        assert (result["version"], result["reverted_from_version"]) == (3, 1)
        assert stored(coder.workspace_id, coder.pk)[2] == (3, "v1", "agent", coder.pk, 1)

    def test_replay_with_the_same_event_id_is_one_version(self, coder: "Agent") -> None:
        arguments = {"agent_id": coder.pk, "to_version": 1, "event_id": "r1"}
        first = TOOL.handler(coder, arguments)

        assert TOOL.handler(coder, arguments) == first
        assert len(stored(coder.workspace_id, coder.pk)) == 3

    def test_a_missing_version_is_a_tool_error(self, coder: "Agent") -> None:
        with pytest.raises(ToolError, match=r"^Version 9 does not exist \(latest is 2\)\.$"):
            TOOL.handler(coder, {"agent_id": coder.pk, "to_version": 9, "event_id": "r1"})

    def test_an_agent_of_another_workspace_is_a_tool_error(self, coder: "Agent") -> None:
        foreign = AgentFactory.create()

        with pytest.raises(ToolError, match="is not an agent of your workspace"):
            TOOL.handler(coder, {"agent_id": foreign.pk, "to_version": 1, "event_id": "r1"})

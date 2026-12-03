from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.revert_playbook import TOOL
from apps.playbooks._playbook_helpers import stored
from apps.playbooks.usecases import update_playbook
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent


def _auth(agent: "Agent") -> AuthContext:
    """A workspace token of the agent's workspace: no token agent, so the
    playbook is the first board's, as before K57."""
    return AuthContext.for_workspace_token(agent.workspace_id, 1)


@pytest.fixture
def agent(db: None) -> "Agent":
    agent = AgentFactory.create(name="Kanban CEO")
    update_playbook.execute(agent.workspace_id, "v1", actor=a_person())
    update_playbook.execute(agent.workspace_id, "v2", actor=a_person())
    return agent


@pytest.mark.integration
@pytest.mark.django_db
class TestRevertPlaybook:
    def test_restores_an_old_version_as_a_new_one_by_the_agent(self, agent: "Agent") -> None:
        result = TOOL.handler(
            agent, _auth(agent), {"to_version": 1, "base_version": 2, "event_id": "r1"}
        )

        assert (result["version"], result["changed"], result["reverted_from_version"]) == (
            3,
            True,
            1,
        )
        assert stored(agent.workspace_id)[2] == (3, "v1", "agent", agent.pk, 1)

    def test_replay_with_the_same_event_id_is_one_version(self, agent: "Agent") -> None:
        first = TOOL.handler(agent, _auth(agent), {"to_version": 1, "event_id": "r1"})

        assert TOOL.handler(agent, _auth(agent), {"to_version": 1, "event_id": "r1"}) == first
        assert len(stored(agent.workspace_id)) == 3

    def test_a_missing_version_is_a_tool_error(self, agent: "Agent") -> None:
        with pytest.raises(ToolError, match=r"^Version 9 does not exist \(latest is 2\)\.$"):
            TOOL.handler(agent, _auth(agent), {"to_version": 9, "event_id": "r1"})

    def test_a_stale_base_version_is_a_tool_error(self, agent: "Agent") -> None:
        with pytest.raises(ToolError, match="is stale"):
            TOOL.handler(
                agent, _auth(agent), {"to_version": 1, "base_version": 1, "event_id": "r1"}
            )

        assert len(stored(agent.workspace_id)) == 2

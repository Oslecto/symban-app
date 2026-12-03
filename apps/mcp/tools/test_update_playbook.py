from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.update_playbook import TOOL
from apps.playbooks._playbook_helpers import revision_count, stored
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
    return AgentFactory.create(name="Kanban CEO")


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdatePlaybook:
    def test_saves_a_version_by_the_calling_agent(self, agent: "Agent") -> None:
        result = TOOL.handler(
            agent, _auth(agent), {"content": "# Rules", "base_version": 0, "event_id": "e1"}
        )

        assert (result["version"], result["changed"], result["reverted_from_version"]) == (
            1,
            True,
            None,
        )
        assert stored(agent.workspace_id) == [(1, "# Rules", "agent", agent.pk, None)]

    def test_replay_with_the_same_event_id_is_one_version(self, agent: "Agent") -> None:
        first = TOOL.handler(agent, _auth(agent), {"content": "# Rules", "event_id": "e1"})
        update_playbook.execute(agent.workspace_id, "a person's edit", actor=a_person())

        replayed = TOOL.handler(agent, _auth(agent), {"content": "# Rules", "event_id": "e1"})

        assert replayed == first
        assert [row[1] for row in stored(agent.workspace_id)] == ["# Rules", "a person's edit"]

    def test_idempotent_same_text_answers_unchanged(self, agent: "Agent") -> None:
        TOOL.handler(agent, _auth(agent), {"content": "same", "event_id": "e1"})

        again = TOOL.handler(agent, _auth(agent), {"content": "same", "event_id": "e2"})

        assert (again["version"], again["changed"]) == (1, False)
        assert revision_count() == 1

    def test_a_text_over_the_limit_is_a_tool_error(self, agent: "Agent") -> None:
        with pytest.raises(ToolError, match=r"^Playbook must be at most 20000 characters"):
            TOOL.handler(agent, _auth(agent), {"content": "x" * 20_001, "event_id": "e1"})

        assert revision_count() == 0

    def test_a_stale_base_version_is_a_tool_error(self, agent: "Agent") -> None:
        TOOL.handler(agent, _auth(agent), {"content": "v1", "event_id": "e1"})

        with pytest.raises(
            ToolError, match=r"^base_version 0 is stale: the playbook is at version 1"
        ):
            TOOL.handler(
                agent, _auth(agent), {"content": "v2", "base_version": 0, "event_id": "e2"}
            )

    def test_a_blank_event_id_is_a_tool_error(self, agent: "Agent") -> None:
        with pytest.raises(ToolError, match="event_id is required"):
            TOOL.handler(agent, _auth(agent), {"content": "v1", "event_id": "  "})

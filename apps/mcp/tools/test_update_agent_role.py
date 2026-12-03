from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.update_agent_role import TOOL
from apps.playbooks._playbook_helpers import revision_count, stored
from apps.playbooks.usecases import update_agent_role
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent


@pytest.fixture
def ceo(db: None) -> "Agent":
    return AgentFactory.create(name="Kanban CEO")


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateAgentRole:
    def test_an_agent_writes_another_agent_role_as_itself(self, ceo: "Agent") -> None:
        coder = AgentFactory.create(workspace_id=ceo.workspace_id)

        result = TOOL.handler(
            ceo, {"agent_id": coder.pk, "content": "# Coder", "base_version": 0, "event_id": "e1"}
        )

        assert (result["version"], result["changed"]) == (1, True)
        assert stored(ceo.workspace_id, coder.pk) == [(1, "# Coder", "agent", ceo.pk, None)]

    def test_replay_with_the_same_event_id_is_one_version(self, ceo: "Agent") -> None:
        arguments = {"agent_id": ceo.pk, "content": "# CEO", "event_id": "e1"}
        first = TOOL.handler(ceo, arguments)
        update_agent_role.execute(ceo.workspace_id, ceo.pk, "a person's edit", actor=a_person())

        assert TOOL.handler(ceo, arguments) == first
        assert [row[1] for row in stored(ceo.workspace_id, ceo.pk)] == ["# CEO", "a person's edit"]

    def test_idempotent_same_text_answers_unchanged(self, ceo: "Agent") -> None:
        TOOL.handler(ceo, {"agent_id": ceo.pk, "content": "same", "event_id": "e1"})

        again = TOOL.handler(ceo, {"agent_id": ceo.pk, "content": "same", "event_id": "e2"})

        assert (again["version"], again["changed"]) == (1, False)
        assert revision_count() == 1

    def test_a_role_over_the_limit_is_a_tool_error(self, ceo: "Agent") -> None:
        with pytest.raises(
            ToolError, match=r"^Role must be at most 10000 characters \(got 10001\)"
        ):
            TOOL.handler(ceo, {"agent_id": ceo.pk, "content": "x" * 10_001, "event_id": "e1"})

        assert revision_count() == 0

    def test_a_stale_base_version_is_a_tool_error(self, ceo: "Agent") -> None:
        TOOL.handler(ceo, {"agent_id": ceo.pk, "content": "v1", "event_id": "e1"})

        with pytest.raises(ToolError, match=r"^base_version 0 is stale: the role is at version 1"):
            TOOL.handler(
                ceo, {"agent_id": ceo.pk, "content": "v2", "base_version": 0, "event_id": "e2"}
            )

    def test_an_agent_of_another_workspace_is_refused_and_nothing_is_saved(
        self, ceo: "Agent"
    ) -> None:
        foreign = AgentFactory.create()

        with pytest.raises(ToolError) as error:
            TOOL.handler(ceo, {"agent_id": foreign.pk, "content": "hijack", "event_id": "e1"})

        assert str(error.value) == (
            f"agent_id {foreign.pk} is not an agent of your workspace (list_agents)."
        )
        assert revision_count() == 0

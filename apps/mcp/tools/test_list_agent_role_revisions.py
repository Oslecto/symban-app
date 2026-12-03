import pytest

from apps.agents.factories import AgentFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.list_agent_role_revisions import TOOL
from apps.playbooks.usecases import update_agent_role
from apps.workspaces.factories import a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListAgentRoleRevisions:
    def test_lists_newest_first_without_the_text(self) -> None:
        coder = AgentFactory.create()
        for text in ("a", "a\nb", "a\nb\nc"):
            update_agent_role.execute(coder.workspace_id, coder.pk, text, actor=a_person())
        scope = FakeAgent(workspace_id=coder.workspace_id)

        result = TOOL.handler(scope, {"agent_id": coder.pk, "limit": 2})

        assert [(r["version"], r["lines_added"], r["length"]) for r in result["revisions"]] == [
            (3, 1, 5),
            (2, 1, 3),
        ]
        assert "content" not in result["revisions"][0]
        older = TOOL.handler(scope, {"agent_id": coder.pk, "before_version": 2})
        assert [r["version"] for r in older["revisions"]] == [1]

    def test_an_agent_of_another_workspace_is_a_tool_error(self) -> None:
        foreign = AgentFactory.create()
        update_agent_role.execute(foreign.workspace_id, foreign.pk, "secret", actor=a_person())

        with pytest.raises(ToolError, match="is not an agent of your workspace"):
            TOOL.handler(
                FakeAgent(workspace_id=AgentFactory.create().workspace_id), {"agent_id": foreign.pk}
            )

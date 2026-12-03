from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.integrations.factories import IntegrationFactory
from apps.integrations.usecases import list_integrations
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.set_integration_enabled import TOOL

if TYPE_CHECKING:
    from apps.integrations.models import Integration


def _stored(integration: "Integration") -> "Integration":
    """The row as stored, read through the use case (tools never touch models)."""
    workspace_id = integration.board.workspace_id
    return next(
        i for i in list_integrations.execute(workspace_id, within=None) if i.pk == integration.pk
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestSetIntegrationEnabled:
    def test_turns_it_off(self) -> None:
        integration = IntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        result = TOOL.handler(
            agent, {"integration_id": integration.pk, "enabled": False, "event_id": "e1"}
        )

        assert (result["changed"], result["integration"]["status"]) == (True, "off")
        assert _stored(integration).enabled is False

    def test_replay_with_the_same_event_id_answers_the_first_result(self) -> None:
        integration = IntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        first = TOOL.handler(
            agent, {"integration_id": integration.pk, "enabled": False, "event_id": "e1"}
        )
        again = TOOL.handler(
            agent, {"integration_id": integration.pk, "enabled": True, "event_id": "e1"}
        )

        assert again == first
        assert _stored(integration).enabled is False

    def test_an_agent_of_another_board_is_a_tool_error(self) -> None:
        integration = IntegrationFactory.create()
        agent = AgentFactory.create(
            board=BoardFactory.create(workspace=integration.board.workspace)
        )

        with pytest.raises(ToolError, match="belongs to board"):
            TOOL.handler(
                agent, {"integration_id": integration.pk, "enabled": False, "event_id": "e1"}
            )

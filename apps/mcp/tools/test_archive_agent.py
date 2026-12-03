import pytest

from apps.agents._archive_helpers import World
from apps.agents.factories import AgentFactory
from apps.agents.usecases import get_agent
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.mcp.tools.archive_agent import TOOL
from apps.mcp.tools.base import ToolError


@pytest.fixture
def world(db: None) -> World:
    return World()


def _archived(agent_id: int) -> bool:
    return get_agent.execute(agent_id).archived_at is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestArchiveAgent:
    def test_an_agent_archives_a_peer_of_its_board(self, world: World) -> None:
        result = TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "a1"})

        archived_at = get_agent.execute(world.coder.pk).archived_at
        assert archived_at is not None
        assert result == {
            "agent": {
                "id": world.coder.pk,
                "name": "Coder",
                "color": "orange",
                "board": {"id": world.board.id, "name": world.board.name},
                "archived_at": archived_at.isoformat(),
                "image_url": None,
            },
            "changed": True,
            "unassigned_task_ids": sorted([world.open_task.pk, world.asked_task.pk]),
            "withdrawn_request_ids": [world.request.pk],
        }

    def test_replay_with_the_same_event_id_answers_the_first_result(self, world: World) -> None:
        first = TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "a1"})

        again = TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "a1"})

        assert again == first

    def test_idempotent_an_archived_agent_answers_unchanged(self, world: World) -> None:
        TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "a1"})

        again = TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "a2"})

        assert (again["changed"], again["unassigned_task_ids"]) == (False, [])

    def test_an_agent_cannot_archive_itself(self, world: World) -> None:
        with pytest.raises(ToolError) as error:
            TOOL.handler(world.coder, {"agent_id": world.coder.pk, "event_id": "a1"})

        assert str(error.value) == "An agent cannot archive itself: ask a person or another agent."
        assert not _archived(world.coder.pk)

    def test_the_workspace_webhook_manager_is_refused(self, world: World) -> None:
        WorkspaceWebhookFactory.create(workspace=world.board.workspace, manager_agent=world.coder)

        with pytest.raises(ToolError) as error:
            TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "a1"})

        assert str(error.value) == (
            "This agent manages the workspace webhook. Choose another manager first."
        )
        assert not _archived(world.coder.pk)

    def test_an_agent_of_another_workspace_reads_as_unknown(self, world: World) -> None:
        foreign = AgentFactory.create()

        with pytest.raises(ToolError) as error:
            TOOL.handler(world.ceo, {"agent_id": foreign.pk, "event_id": "a1"})

        assert str(error.value) == (
            f"agent_id {foreign.pk} is not an agent of your workspace (list_agents)."
        )
        assert not _archived(foreign.pk)

import pytest

from apps.agents._archive_helpers import World
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent, get_agent
from apps.boards.factories import BoardFactory
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.unarchive_agent import TOOL


@pytest.fixture
def world(db: None) -> World:
    world = World()
    archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)
    return world


def _archived(agent_id: int) -> bool:
    return get_agent.execute(agent_id).archived_at is not None


@pytest.mark.integration
@pytest.mark.django_db
class TestUnarchiveAgent:
    def test_an_agent_restores_a_peer_of_its_board(self, world: World) -> None:
        result = TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "u1"})

        assert result == {
            "agent": {
                "id": world.coder.pk,
                "name": "Coder",
                "color": "orange",
                "board": {"id": world.board.id, "name": world.board.name},
                "archived_at": None,
                "image_url": None,
            },
            "changed": True,
        }
        assert not _archived(world.coder.pk)

    def test_replay_with_the_same_event_id_restores_once(self, world: World) -> None:
        first = TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "u1"})
        archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person)

        again = TOOL.handler(world.ceo, {"agent_id": world.coder.pk, "event_id": "u1"})

        assert (again["changed"], first["changed"]) == (True, True)
        assert _archived(world.coder.pk)

    def test_idempotent_an_active_agent_answers_unchanged(self, world: World) -> None:
        result = TOOL.handler(world.ceo, {"agent_id": world.ceo.pk, "event_id": "u1"})

        assert result["changed"] is False

    def test_an_agent_of_another_board_is_refused(self, world: World) -> None:
        outsider = AgentFactory.create(board=BoardFactory.create(workspace=world.board.workspace))

        with pytest.raises(ToolError, match=r"^as_agent \d+ belongs to board"):
            TOOL.handler(outsider, {"agent_id": world.coder.pk, "event_id": "u1"})

        assert _archived(world.coder.pk)

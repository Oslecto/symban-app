from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.entities import AgentData
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import (
    AgentNameAlreadyTaken,
    AgentNeedsABoard,
    InvalidAgentColor,
    InvalidAgentName,
)
from apps.agents.factories import AgentFactory
from apps.agents.models import Agent, ProcessedEvent
from apps.agents.usecases import create_agent
from apps.boards._archive_helpers import archive_board
from apps.boards.domain.exceptions import BoardArchived, BoardNotFound
from apps.boards.factories import BoardFactory
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.workspaces.models import Workspace


@pytest.fixture
def workspace(db: None) -> "Workspace":
    """A workspace with its first board: an agent needs one (K57.1)."""
    return _with_a_board(WorkspaceFactory.create())


def _with_a_board(workspace: "Workspace") -> "Workspace":
    BoardFactory.create(workspace=workspace)
    return workspace


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateAgent:
    def test_persists_the_normalized_agent(self, workspace: "Workspace") -> None:
        agent = create_agent.execute(
            workspace.id, AgentData(name="  Claude   coder ", color=" Indigo ")
        )

        persisted = Agent.objects.get(pk=agent.pk)
        assert (persisted.workspace_id, persisted.name, persisted.color) == (
            workspace.id,
            "Claude coder",
            "indigo",
        )

    def test_rejects_a_blank_name_without_writing(self, workspace: "Workspace") -> None:
        with pytest.raises(InvalidAgentName):
            create_agent.execute(workspace.id, AgentData(name=" ", color="indigo"))

        assert Agent.objects.count() == 0

    def test_an_archived_board_is_refused(self, workspace: "Workspace") -> None:
        # K157.5 (from the K157.4 review): an archived board takes no write.
        board = BoardFactory.create(workspace=workspace)
        archive_board(board.pk)

        with pytest.raises(BoardArchived, match="Unarchive it first"):
            create_agent.execute(
                workspace.id, AgentData(name="Coder", color="indigo"), board_id=board.pk
            )

        assert Agent.objects.count() == 0

    def test_rejects_a_color_outside_the_palette(self, workspace: "Workspace") -> None:
        with pytest.raises(InvalidAgentColor):
            create_agent.execute(workspace.id, AgentData(name="Coder", color="#4338ca"))

        assert Agent.objects.count() == 0

    def test_rejects_a_case_variant_on_the_same_board(self, workspace: "Workspace") -> None:
        create_agent.execute(workspace.id, AgentData(name="Coder", color="indigo"))

        with pytest.raises(
            AgentNameAlreadyTaken,
            match=r"^An agent with this name already exists on this board\.$",
        ):
            create_agent.execute(workspace.id, AgentData(name="CODER", color="violet"))

        assert list(Agent.objects.values_list("name", flat=True)) == ["Coder"]

    def test_creates_on_the_board_asked_for(self, workspace: "Workspace") -> None:
        newer = BoardFactory.create(workspace=workspace, name="Security")

        agent = create_agent.execute(
            workspace.id, AgentData(name="Scanner", color="indigo"), board_id=newer.id
        )

        assert Agent.objects.get(pk=agent.pk).board_id == newer.id

    def test_allows_the_same_name_on_another_board(self, workspace: "Workspace") -> None:
        # K57.3: the Claude of the Kanban IA board and its copy on Security.
        newer = BoardFactory.create(workspace=workspace, name="Security")
        first = create_agent.execute(workspace.id, AgentData(name="Claude", color="olive"))

        copy = create_agent.execute(
            workspace.id, AgentData(name="Claude", color="olive"), board_id=newer.id
        )

        assert copy.pk != first.pk
        assert sorted(Agent.objects.values_list("name", "board_id")) == sorted(
            [("Claude", first.board_id), ("Claude", newer.id)]
        )

    def test_a_board_of_another_workspace_is_not_found(self, workspace: "Workspace") -> None:
        foreign = BoardFactory.create()

        with pytest.raises(BoardNotFound):
            create_agent.execute(
                workspace.id, AgentData(name="Coder", color="indigo"), board_id=foreign.id
            )

        assert Agent.objects.count() == 0

    def test_an_agent_creates_on_its_own_board_by_default(self, workspace: "Workspace") -> None:
        newer = BoardFactory.create(workspace=workspace, name="Security")
        scanner = AgentFactory.create(workspace=workspace, board=newer, name="Scanner")

        agent = create_agent.execute(
            workspace.id, AgentData(name="Auditor", color="indigo"), actor=Actor.agent(scanner.pk)
        )

        assert Agent.objects.get(pk=agent.pk).board_id == newer.id

    def test_puts_the_agent_on_the_workspace_oldest_board(self, workspace: "Workspace") -> None:
        BoardFactory.create(workspace=workspace, name="A newer board")
        oldest = workspace.boards.order_by("created_at", "id").first()
        assert oldest is not None

        agent = create_agent.execute(workspace.id, AgentData(name="Coder", color="indigo"))

        assert Agent.objects.get(pk=agent.pk).board_id == oldest.pk

    def test_refuses_a_workspace_without_boards(self) -> None:
        workspace = WorkspaceFactory.create()

        with pytest.raises(
            AgentNeedsABoard, match=r"^Create a board first: an agent belongs to a board\.$"
        ):
            create_agent.execute(workspace.id, AgentData(name="Coder", color="indigo"))

        assert Agent.objects.count() == 0

    def test_allows_the_same_name_in_another_workspace(self, workspace: "Workspace") -> None:
        other = _with_a_board(WorkspaceFactory.create())
        create_agent.execute(workspace.id, AgentData(name="Coder", color="indigo"))

        agent = create_agent.execute(other.id, AgentData(name="Coder", color="indigo"))

        assert Agent.objects.get(pk=agent.pk).workspace_id == other.id


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateAgentFromAnEvent:
    """The MCP create_agent tool passes the (as_agent, event_id) it was called
    with; the UI passes none."""

    def test_replay_returns_the_agent_the_first_call_created(self, workspace: "Workspace") -> None:
        caller = AgentFactory.create(workspace=workspace, name="Caller")
        event = agent_event(caller.id, "evt-1")

        first = create_agent.execute(workspace.id, AgentData(name="Coder", color="indigo"), event)
        second = create_agent.execute(workspace.id, AgentData(name="Coder", color="indigo"), event)

        assert second.pk == first.pk
        assert sorted(Agent.objects.values_list("name", flat=True)) == ["Caller", "Coder"]
        recorded = ProcessedEvent.objects.get(agent_id=caller.id, event_id="evt-1")
        assert recorded.result == {"agent_id": first.pk}

    def test_a_failed_call_does_not_use_up_its_event_id(self, workspace: "Workspace") -> None:
        caller = AgentFactory.create(workspace=workspace, name="Caller")
        event = agent_event(caller.id, "evt-1")

        with pytest.raises(AgentNameAlreadyTaken):
            create_agent.execute(workspace.id, AgentData(name="caller", color="indigo"), event)
        agent = create_agent.execute(workspace.id, AgentData(name="Coder", color="indigo"), event)

        assert Agent.objects.get(pk=agent.pk).name == "Coder"

import pytest

from apps.agents.domain.exceptions import AgentArchived, AgentNotFound
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent, get_agent, get_workspace_agent, list_agents
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.factories import BoardFactory
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestGetAgent:
    def test_returns_the_agent_with_its_workspace(self) -> None:
        agent = AgentFactory.create(name="Coder")

        found = get_agent.execute(agent.id)

        assert (found.id, found.name, found.workspace_id) == (agent.id, "Coder", agent.workspace_id)

    def test_raises_for_an_unknown_agent(self) -> None:
        with pytest.raises(AgentNotFound, match=r"^Agent not found\.$"):
            get_agent.execute(999_999)


@pytest.mark.integration
@pytest.mark.django_db
class TestGetWorkspaceAgent:
    def test_returns_the_agent_of_that_workspace(self) -> None:
        agent = AgentFactory.create(name="Coder")

        found = get_workspace_agent.execute(agent.workspace_id, agent.id)

        assert (found.id, found.name, found.workspace_id) == (agent.id, "Coder", agent.workspace_id)

    def test_raises_for_an_agent_of_another_workspace(self) -> None:
        # The same error as for an unknown id: a caller cannot probe which
        # agent ids exist in other workspaces.
        foreign = AgentFactory.create()
        mine = WorkspaceFactory.create()

        with pytest.raises(AgentNotFound, match=r"^Agent not found\.$"):
            get_workspace_agent.execute(mine.id, foreign.id)

    def test_raises_for_an_unknown_agent(self) -> None:
        workspace = WorkspaceFactory.create()

        with pytest.raises(AgentNotFound, match=r"^Agent not found\.$"):
            get_workspace_agent.execute(workspace.id, 999_999)

    def test_an_archived_agent_cannot_act(self) -> None:
        # K109: as_agent is resolved here.
        agent = AgentFactory.create()
        archive_agent.execute(agent.workspace_id, agent.id, actor=a_person())

        with pytest.raises(AgentArchived, match=rf"^Agent {agent.id} is archived"):
            get_workspace_agent.execute(agent.workspace_id, agent.id)


@pytest.mark.integration
@pytest.mark.django_db
class TestListAgents:
    def test_lists_only_the_agents_of_the_workspace_by_name(self) -> None:
        workspace = WorkspaceFactory.create()
        AgentFactory.create(workspace=workspace, name="Reviewer")
        AgentFactory.create(workspace=workspace, name="Coder")
        AgentFactory.create(name="Elsewhere")

        assert [agent.name for agent in list_agents.execute(workspace.id, within=None)] == [
            "Coder",
            "Reviewer",
        ]

    def test_is_empty_for_a_workspace_without_agents(self) -> None:
        assert list_agents.execute(WorkspaceFactory.create().id, within=None) == []

    def test_board_id_lists_only_that_board_agents(self) -> None:
        # K57.3: the same name on two boards, told apart by the board.
        claude = AgentFactory.create(name="Claude")
        security = BoardFactory.create(workspace_id=claude.workspace_id, name="Security")
        copy = AgentFactory.create(name="Claude", board=security)
        scanner = AgentFactory.create(name="Scanner", board=security)

        listed = list_agents.execute(claude.workspace_id, board_id=security.id, within=None)

        assert [(agent.id, agent.board.name) for agent in listed] == [
            (copy.id, "Security"),
            (scanner.id, "Security"),
        ]
        assert [a.id for a in list_agents.execute(claude.workspace_id, within=None)] == [
            claude.id,
            copy.id,
            scanner.id,
        ]

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        workspace = BoardFactory.create().workspace

        with pytest.raises(BoardNotFound):
            list_agents.execute(workspace.id, board_id=BoardFactory.create().id, within=None)

    def test_archived_agents_only_with_include_archived(self) -> None:
        workspace = WorkspaceFactory.create()
        coder = AgentFactory.create(workspace=workspace, name="Coder")
        AgentFactory.create(workspace=workspace, name="Reviewer")
        archive_agent.execute(workspace.id, coder.id, actor=a_person())

        active = list_agents.execute(workspace.id, within=None)
        every = list_agents.execute(workspace.id, include_archived=True, within=None)

        assert [a.name for a in active] == ["Reviewer"]
        assert [a.name for a in every] == ["Coder", "Reviewer"]

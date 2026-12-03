import re
from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.agents.gateways import event_gateway
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import (
    BoardNameAlreadyTaken,
    BoardNeedsAPerson,
    InvalidBoardName,
    InvalidKeyPrefix,
    TeamNotAvailable,
    TeamRequired,
    UnknownBoardTemplate,
)
from apps.boards.gateways import board_access_gateway
from apps.boards.models import Board, BoardMember, Column
from apps.boards.usecases import create_board
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    UserFactory,
    WorkspaceFactory,
)

if TYPE_CHECKING:
    from apps.workspaces.models import Workspace


@pytest.fixture
def workspace(db: None) -> "Workspace":
    return WorkspaceFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoard:
    def test_persists_the_board_in_the_workspace(self, workspace: "Workspace") -> None:
        board = create_board.execute(workspace.id, BoardData(name="Backlog"))

        persisted = Board.objects.get(pk=board.pk)
        assert (persisted.workspace_id, persisted.name) == (workspace.id, "Backlog")

    def test_the_key_prefix_is_the_first_letter_of_the_name(self, workspace: "Workspace") -> None:
        board = create_board.execute(workspace.id, BoardData(name="Segurança — Loja Web"))

        persisted = Board.objects.get(pk=board.pk)
        assert (persisted.key_prefix, persisted.next_task_number) == ("S", 1)

    def test_a_given_key_prefix_wins_over_the_default(self, workspace: "Workspace") -> None:
        board = create_board.execute(
            workspace.id, BoardData(name="Segurança — Loja Web", key_prefix=" sec ")
        )

        assert Board.objects.get(pk=board.pk).key_prefix == "SEC"

    def test_rejects_an_invalid_key_prefix_without_writing(self, workspace: "Workspace") -> None:
        with pytest.raises(InvalidKeyPrefix, match=r"^Card key prefix must be 1 to 5 letters"):
            create_board.execute(workspace.id, BoardData(name="Sales", key_prefix="K1"))

        assert Board.objects.count() == 0

    def test_normalizes_the_name_before_saving(self, workspace: "Workspace") -> None:
        board = create_board.execute(workspace.id, BoardData(name="  Agent   queue "))

        assert Board.objects.get(pk=board.pk).name == "Agent queue"

    def test_rejects_a_blank_name_without_writing(self, workspace: "Workspace") -> None:
        with pytest.raises(InvalidBoardName):
            create_board.execute(workspace.id, BoardData(name="   "))

        assert Board.objects.count() == 0

    def test_rejects_a_duplicate_name_in_the_same_workspace(self, workspace: "Workspace") -> None:
        create_board.execute(workspace.id, BoardData(name="Backlog"))

        with pytest.raises(BoardNameAlreadyTaken):
            create_board.execute(workspace.id, BoardData(name="Backlog"))

        assert Board.objects.filter(name="Backlog").count() == 1

    def test_rejects_a_case_variant_in_the_same_workspace(self, workspace: "Workspace") -> None:
        create_board.execute(workspace.id, BoardData(name="Backlog"))

        message = "A board with this name already exists in this workspace."
        with pytest.raises(BoardNameAlreadyTaken, match=f"^{re.escape(message)}$"):
            create_board.execute(workspace.id, BoardData(name="BACKLOG"))

        assert list(Board.objects.values_list("name", flat=True)) == ["Backlog"]

    def test_allows_the_same_name_in_another_workspace(self, workspace: "Workspace") -> None:
        other = WorkspaceFactory.create()
        create_board.execute(workspace.id, BoardData(name="Backlog"))

        board = create_board.execute(other.id, BoardData(name=" Backlog "))

        assert Board.objects.get(pk=board.pk).workspace_id == other.id


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoardColumns:
    def test_starts_with_the_default_columns_in_order(self, workspace: "Workspace") -> None:
        board = create_board.execute(workspace.id, BoardData(name="Backlog"))

        columns = Column.objects.filter(board_id=board.pk).order_by("position")
        assert [(c.name, c.position) for c in columns] == [
            ("To do", 0),
            ("Doing", 1),
            ("Done", 2),
        ]

    def test_creates_no_columns_when_the_name_is_taken(self, workspace: "Workspace") -> None:
        create_board.execute(workspace.id, BoardData(name="Backlog"))

        with pytest.raises(BoardNameAlreadyTaken):
            create_board.execute(workspace.id, BoardData(name="backlog"))

        assert Column.objects.count() == 3

    def test_starts_with_the_columns_of_the_chosen_template(self, workspace: "Workspace") -> None:
        board = create_board.execute(
            workspace.id, BoardData(name="Pipeline", template="prospecting")
        )

        columns = Column.objects.filter(board_id=board.pk).order_by("position")
        assert [(c.name, c.position) for c in columns] == [
            ("Lead", 0),
            ("Contacted", 1),
            ("Meeting", 2),
            ("Proposal", 3),
            ("Won/Lost", 4),
        ]

    def test_rejects_an_unknown_template_without_writing(self, workspace: "Workspace") -> None:
        with pytest.raises(UnknownBoardTemplate):
            create_board.execute(workspace.id, BoardData(name="Pipeline", template="kanban"))

        assert (Board.objects.count(), Column.objects.count()) == (0, 0)


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoardAsAnAgent:
    def test_records_the_event_with_the_board(self, workspace: "Workspace") -> None:
        agent = AgentFactory.create(workspace=workspace)

        event = agent_event(agent.id, "evt-1")

        board = create_board.execute(
            workspace.id, BoardData(name="Pipeline", template="dev"), event
        )

        assert event_gateway.get_result(event) == {"board_id": board.id}

    def test_replay_returns_the_first_board_and_creates_nothing(
        self, workspace: "Workspace"
    ) -> None:
        agent = AgentFactory.create(workspace=workspace)
        event = agent_event(agent.id, "evt-1")

        first = create_board.execute(
            workspace.id, BoardData(name="Pipeline", template="dev"), event
        )
        second = create_board.execute(
            workspace.id, BoardData(name="Pipeline", template="dev"), event
        )

        assert second.id == first.id
        # Not counting the agent's own board (K57.1), which has no columns.
        assert (Board.objects.exclude(pk=agent.board_id).count(), Column.objects.count()) == (1, 5)

    def test_a_failed_call_does_not_use_up_the_event(self, workspace: "Workspace") -> None:
        agent = AgentFactory.create(workspace=workspace)
        create_board.execute(workspace.id, BoardData(name="Pipeline"))
        event = agent_event(agent.id, "evt-1")

        with pytest.raises(BoardNameAlreadyTaken):
            create_board.execute(workspace.id, BoardData(name="pipeline"), event)
        board = create_board.execute(workspace.id, BoardData(name="Pipeline 2"), event)

        assert board.name == "Pipeline 2"

    def test_replay_with_another_key_prefix_keeps_the_first_one(
        self, workspace: "Workspace"
    ) -> None:
        agent = AgentFactory.create(workspace=workspace)
        event = agent_event(agent.id, "evt-1")

        first = create_board.execute(workspace.id, BoardData(name="Ops", key_prefix="OPS"), event)
        second = create_board.execute(workspace.id, BoardData(name="Ops", key_prefix="X"), event)

        assert (second.id, Board.objects.get(pk=first.id).key_prefix) == (first.id, "OPS")
        assert Board.objects.filter(name="Ops").count() == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoardAccess:
    """K395.6: who opens a new board, and who manages it."""

    def test_a_board_is_open_to_the_workspace_by_default(self, workspace: "Workspace") -> None:
        board = create_board.execute(workspace.id, BoardData(name="Open"))

        assert Board.objects.get(pk=board.pk).visibility == BoardVisibility.WORKSPACE

    def test_a_person_creates_a_private_board_and_becomes_its_member(
        self, workspace: "Workspace"
    ) -> None:
        person = MembershipFactory.create(workspace=workspace).user

        board = create_board.execute(
            workspace.id,
            BoardData(name="Notes", visibility=BoardVisibility.PRIVATE),
            actor=Actor.person(person.pk),
        )

        stored = Board.objects.get(pk=board.pk)
        assert (stored.visibility, stored.created_by_id) == (BoardVisibility.PRIVATE, person.pk)
        assert list(
            BoardMember.objects.filter(board=board).values_list("person_id", flat=True)
        ) == [person.pk]

    def test_the_creator_is_a_member_of_a_workspace_board_too(self, workspace: "Workspace") -> None:
        person = MembershipFactory.create(workspace=workspace).user

        board = create_board.execute(
            workspace.id, BoardData(name="Open"), actor=Actor.person(person.pk)
        )

        assert BoardMember.objects.filter(board=board, person=person).exists()

    def test_an_agent_creates_a_board_with_no_creator_nor_member(
        self, workspace: "Workspace"
    ) -> None:
        agent = AgentFactory.create(workspace=workspace)

        board = create_board.execute(
            workspace.id, BoardData(name="By agent"), actor=Actor.agent(agent.pk)
        )

        assert Board.objects.get(pk=board.pk).created_by_id is None
        assert not BoardMember.objects.filter(board=board).exists()


def _members(board_id: int) -> list[int]:
    return list(BoardMember.objects.filter(board_id=board_id).values_list("person_id", flat=True))


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoardOverMcp:
    """K395.7: over MCP (a credential given) the board is always private,
    with the credential's person as its creator and first member."""

    def test_a_members_connection_creates_a_private_board_with_them_as_member(
        self, workspace: "Workspace"
    ) -> None:
        person = MembershipFactory.create(workspace=workspace, role=Role.MEMBER).user
        agent = AgentFactory.create(workspace=workspace)

        board = create_board.execute(
            workspace.id,
            BoardData(name="Notes"),
            agent_event(agent.id, "evt-1"),
            actor=Actor.agent(agent.pk),
            credential=AuthContext.for_oauth(workspace.id, 7, person_id=person.pk),
        )

        stored = Board.objects.get(pk=board.pk)
        assert (stored.visibility, stored.created_by_id) == (BoardVisibility.PRIVATE, person.pk)
        assert _members(board.pk) == [person.pk]

    def test_a_workspace_token_without_an_agent_creates_it_for_its_person(
        self, workspace: "Workspace"
    ) -> None:
        person = MembershipFactory.create(workspace=workspace).user

        board = create_board.execute(
            workspace.id,
            BoardData(name="Notes"),
            credential=AuthContext.for_workspace_token(workspace.id, 7, person_id=person.pk),
        )

        stored = Board.objects.get(pk=board.pk)
        assert (stored.visibility, stored.created_by_id) == (BoardVisibility.PRIVATE, person.pk)
        assert _members(board.pk) == [person.pk]

    def test_replay_keeps_one_board_and_one_member(self, workspace: "Workspace") -> None:
        person = MembershipFactory.create(workspace=workspace).user
        agent = AgentFactory.create(workspace=workspace)
        event = agent_event(agent.id, "evt-1")
        credential = AuthContext.for_oauth(workspace.id, 7, person_id=person.pk)

        first = create_board.execute(
            workspace.id, BoardData(name="Notes"), event, credential=credential
        )
        second = create_board.execute(
            workspace.id, BoardData(name="Notes"), event, credential=credential
        )

        assert second.id == first.id
        assert Board.objects.filter(name="Notes").count() == 1
        assert _members(first.pk) == [person.pk]

    def test_an_owner_opens_the_new_board_without_being_a_member(
        self, workspace: "Workspace"
    ) -> None:
        owner = MembershipFactory.create(workspace=workspace, role=Role.OWNER).user
        person = MembershipFactory.create(workspace=workspace, role=Role.MEMBER).user
        outsider = MembershipFactory.create(workspace=workspace, role=Role.MEMBER).user

        board = create_board.execute(
            workspace.id,
            BoardData(name="Notes"),
            credential=AuthContext.for_oauth(workspace.id, 7, person_id=person.pk),
        )

        assert board_access_gateway.can_access(workspace.id, board.pk, owner.pk)
        assert not board_access_gateway.can_access(workspace.id, board.pk, outsider.pk)

    @pytest.mark.parametrize("kind", ["workspace_token", "oauth"])
    def test_a_deactivated_person_still_in_the_workspace_is_refused(
        self, workspace: "Workspace", kind: str
    ) -> None:
        # Review on K395.7: the same rule as an OAuth connection (K107), which
        # lasts only while its person's account is active.
        person = MembershipFactory.create(workspace=workspace, user__is_active=False).user
        build = AuthContext.for_oauth if kind == "oauth" else AuthContext.for_workspace_token

        with pytest.raises(BoardNeedsAPerson):
            create_board.execute(
                workspace.id,
                BoardData(name="Notes"),
                credential=build(workspace.id, 7, person_id=person.pk),
            )

        assert not Board.objects.filter(name="Notes").exists()

    @pytest.mark.parametrize(
        "credential_of",
        [
            pytest.param(
                lambda ws, agent, gone: AuthContext.for_agent_token(ws, 7, agent), id="agent-token"
            ),
            pytest.param(
                lambda ws, agent, gone: AuthContext.for_workspace_token(ws, 7), id="no-person"
            ),
            pytest.param(
                lambda ws, agent, gone: AuthContext.for_workspace_token(ws, 7, person_id=gone),
                id="person-left",
            ),
            pytest.param(
                lambda ws, agent, gone: AuthContext.for_oauth(ws, 7, person_id=gone),
                id="oauth-person-left",
            ),
        ],
    )
    def test_a_credential_without_a_person_of_the_workspace_is_refused_creating_nothing(
        self, workspace: "Workspace", credential_of: Callable[[int, int, int], AuthContext]
    ) -> None:
        agent = AgentFactory.create(workspace=workspace)
        gone = UserFactory.create()
        credential = credential_of(workspace.id, agent.pk, gone.pk)
        event = agent_event(agent.id, "evt-1")

        with pytest.raises(
            BoardNeedsAPerson,
            match=r"^Create the board on the page or from a person's connection\.$",
        ):
            create_board.execute(
                workspace.id, BoardData(name="Notes"), event, credential=credential
            )

        assert not Board.objects.filter(name="Notes").exists()
        assert not BoardMember.objects.exists()
        assert Column.objects.count() == 0


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateBoardWithATeam:
    """K398.5: "New board" gives the board one of the creator's teams
    (any team for an Owner); MCP still makes a private board with none."""

    def test_a_person_creates_a_team_board_of_their_team(self, workspace: "Workspace") -> None:
        person = MembershipFactory.create(workspace=workspace).user_id
        team = TeamFactory.create(workspace=workspace)
        TeamMemberFactory.create(team=team, person_id=person)

        board = create_board.execute(
            workspace.id,
            BoardData(name="Ads", visibility=BoardVisibility.TEAM, team_id=team.pk),
            actor=Actor.person(person),
        )

        stored = Board.objects.get(pk=board.pk)
        assert (stored.visibility, stored.team_id) == (BoardVisibility.TEAM, team.pk)
        assert _members(board.pk) == [person]

    def test_an_owner_gives_it_any_team(self, workspace: "Workspace") -> None:
        owner = MembershipFactory.create(workspace=workspace, role=Role.OWNER).user_id
        team = TeamFactory.create(workspace=workspace)

        board = create_board.execute(
            workspace.id,
            BoardData(name="Ads", visibility=BoardVisibility.PRIVATE, team_id=team.pk),
            actor=Actor.person(owner),
        )

        assert Board.objects.get(pk=board.pk).team_id == team.pk

    def test_a_team_they_are_not_in_creates_nothing(self, workspace: "Workspace") -> None:
        person = MembershipFactory.create(workspace=workspace).user_id
        team = TeamFactory.create(workspace=workspace)

        with pytest.raises(TeamNotAvailable):
            create_board.execute(
                workspace.id,
                BoardData(name="Ads", visibility=BoardVisibility.TEAM, team_id=team.pk),
                actor=Actor.person(person),
            )

        assert not Board.objects.filter(name="Ads").exists()

    def test_no_team_without_a_person_creating_it(self, workspace: "Workspace") -> None:
        team = TeamFactory.create(workspace=workspace)

        with pytest.raises(TeamNotAvailable):
            create_board.execute(
                workspace.id,
                BoardData(name="Ads", visibility=BoardVisibility.TEAM, team_id=team.pk),
            )

    def test_a_team_board_needs_its_team(self, workspace: "Workspace") -> None:
        person = MembershipFactory.create(workspace=workspace).user_id

        with pytest.raises(TeamRequired):
            create_board.execute(
                workspace.id,
                BoardData(name="Ads", visibility=BoardVisibility.TEAM),
                actor=Actor.person(person),
            )

    def test_a_workspace_board_drops_the_team(self, workspace: "Workspace") -> None:
        owner = MembershipFactory.create(workspace=workspace, role=Role.OWNER).user_id
        team = TeamFactory.create(workspace=workspace)

        board = create_board.execute(
            workspace.id, BoardData(name="Ads", team_id=team.pk), actor=Actor.person(owner)
        )

        assert Board.objects.get(pk=board.pk).team_id is None

    def test_mcp_makes_a_private_board_with_no_team(self, workspace: "Workspace") -> None:
        # Request 449, decision 10: the team is chosen on the page only.
        person = MembershipFactory.create(workspace=workspace).user_id
        team = TeamFactory.create(workspace=workspace)
        TeamMemberFactory.create(team=team, person_id=person)

        board = create_board.execute(
            workspace.id,
            BoardData(name="Ads", visibility=BoardVisibility.TEAM, team_id=team.pk),
            credential=AuthContext.for_workspace_token(workspace.id, 7, person_id=person),
        )

        stored = Board.objects.get(pk=board.pk)
        assert (stored.visibility, stored.team_id) == (BoardVisibility.PRIVATE, None)
        assert _members(board.pk) == [person]

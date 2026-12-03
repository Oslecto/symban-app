import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._access_helpers import Team, squad, team
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import (
    AccessChangeNotAllowed,
    BoardNotFound,
    TeamNotAvailable,
    TeamRequired,
)
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import create_board, get_board, set_board_visibility
from apps.dispatches._routing_helpers import Workspace
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, TeamMemberFactory

PRIVATE, WORKSPACE = BoardVisibility.PRIVATE, BoardVisibility.WORKSPACE


def _visibility(workspace_id: int, board_id: int) -> str:
    return get_board.execute(workspace_id, board_id).visibility


@pytest.mark.integration
@pytest.mark.django_db
class TestSetBoardVisibility:
    def test_the_creator_makes_the_board_private(self) -> None:
        t = team()

        changed = set_board_visibility.execute(
            t.workspace_id, t.board_id, PRIVATE, actor=t.as_(t.creator)
        )

        assert (changed, _visibility(t.workspace_id, t.board_id)) == (True, PRIVATE)

    def test_an_owner_changes_it_without_becoming_a_member(self) -> None:
        t = team(PRIVATE)

        set_board_visibility.execute(t.workspace_id, t.board_id, WORKSPACE, actor=t.as_(t.owner))

        assert _visibility(t.workspace_id, t.board_id) == WORKSPACE
        assert board_access_gateway.member_ids(t.board_id) == [t.creator]

    def test_a_member_who_did_not_create_it_may_not(self) -> None:
        t = team()

        with pytest.raises(
            AccessChangeNotAllowed, match="creator, its team's leaders or a workspace Owner"
        ):
            set_board_visibility.execute(t.workspace_id, t.board_id, PRIVATE, actor=t.as_(t.member))

        assert _visibility(t.workspace_id, t.board_id) == WORKSPACE

    def test_an_agent_never_changes_it(self) -> None:
        # Managed on the page only (ADR-001, Board access).
        t = team()
        agent = AgentFactory.create(board_id=t.board_id)

        with pytest.raises(AccessChangeNotAllowed):
            set_board_visibility.execute(
                t.workspace_id, t.board_id, PRIVATE, actor=Actor.agent(agent.pk)
            )

        assert _visibility(t.workspace_id, t.board_id) == WORKSPACE

    def test_a_board_out_of_reach_is_not_found(self) -> None:
        t = team(PRIVATE)
        outsider = BoardFactory.create().id

        with pytest.raises(BoardNotFound):
            set_board_visibility.execute(t.workspace_id, outsider, WORKSPACE, actor=t.as_(t.owner))

    def test_going_private_with_no_member_adds_who_did_it(self) -> None:
        # A board from before K395.6 has no member: it never ends up open
        # to the Owners only.
        t = team()
        board_access_gateway.remove_member(t.board_id, t.creator)

        set_board_visibility.execute(t.workspace_id, t.board_id, PRIVATE, actor=t.as_(t.owner))

        assert board_access_gateway.member_ids(t.board_id) == [t.owner]

    def test_back_and_forth_keeps_the_members(self) -> None:
        t = team(PRIVATE)
        board_access_gateway.add_member(t.board_id, t.member)

        for visibility in (WORKSPACE, PRIVATE):
            set_board_visibility.execute(
                t.workspace_id, t.board_id, visibility, actor=t.as_(t.creator)
            )

        assert _visibility(t.workspace_id, t.board_id) == PRIVATE
        assert board_access_gateway.member_ids(t.board_id) == sorted([t.creator, t.member])

    def test_idempotent_twice_publishes_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        owner = MembershipFactory.create(workspace_id=ws.id, role=Role.OWNER).user_id
        board_id = ws.task.column.board_id
        t = team()

        results = [
            set_board_visibility.execute(ws.id, board_id, PRIVATE, actor=t.as_(owner))
            for _ in range(2)
        ]

        [row] = ws.rows()
        assert results == [True, False]
        assert row.event == "board.access_changed"
        assert row.payload["change"]["details"] == {"visibility": "private", "team": None}


TEAM = BoardVisibility.TEAM


def _shape(t: Team) -> tuple[str, int | None]:
    board = get_board.execute(t.workspace_id, t.board_id)
    return board.visibility, board.team_id


@pytest.mark.integration
@pytest.mark.django_db
class TestTeams:
    """K398.4: a board's team on its Access page."""

    def test_the_creator_gives_the_board_one_of_their_teams(self) -> None:
        t = team()
        s = squad(t)
        set_board_visibility.execute(
            t.workspace_id, t.board_id, TEAM, team_id=s.team_id, actor=t.as_(t.owner)
        )

        assert _shape(t) == (TEAM, s.team_id)

    def test_a_team_board_needs_its_team(self) -> None:
        t = team()

        with pytest.raises(TeamRequired):
            set_board_visibility.execute(t.workspace_id, t.board_id, TEAM, actor=t.as_(t.creator))

        assert _shape(t) == (WORKSPACE, None)

    def test_a_private_board_with_a_team_back_to_workspace_drops_the_team(self) -> None:
        # Review 21861: one UPDATE, never a workspace board with a team.
        t = team()
        s = squad(t)
        set_board_visibility.execute(
            t.workspace_id, t.board_id, PRIVATE, team_id=s.team_id, actor=t.as_(t.owner)
        )

        set_board_visibility.execute(
            t.workspace_id, t.board_id, WORKSPACE, team_id=s.team_id, actor=t.as_(t.owner)
        )

        assert _shape(t) == (WORKSPACE, None)

    def test_a_leader_of_its_team_manages_the_board(self) -> None:
        t = team()
        s = squad(t)
        set_board_visibility.execute(
            t.workspace_id, t.board_id, TEAM, team_id=s.team_id, actor=t.as_(t.owner)
        )

        set_board_visibility.execute(
            t.workspace_id, t.board_id, PRIVATE, team_id=s.team_id, actor=t.as_(s.leader)
        )

        assert _shape(t) == (PRIVATE, s.team_id)

    def test_a_plain_member_of_its_team_may_not(self) -> None:
        t = team()
        s = squad(t)
        set_board_visibility.execute(
            t.workspace_id, t.board_id, TEAM, team_id=s.team_id, actor=t.as_(t.owner)
        )

        with pytest.raises(AccessChangeNotAllowed):
            set_board_visibility.execute(
                t.workspace_id, t.board_id, WORKSPACE, actor=t.as_(s.teammate)
            )

    def test_a_leader_of_another_team_does_not_reach_it(self) -> None:
        # A Team board of Growth is out of the Dev leader's reach: not
        # found, as if it did not exist.
        t = team()
        growth, dev = squad(t), squad(t, "Dev")
        set_board_visibility.execute(
            t.workspace_id, t.board_id, TEAM, team_id=growth.team_id, actor=t.as_(t.owner)
        )

        with pytest.raises(BoardNotFound):
            set_board_visibility.execute(
                t.workspace_id, t.board_id, TEAM, team_id=dev.team_id, actor=t.as_(dev.leader)
            )

        assert _shape(t) == (TEAM, growth.team_id)

    def test_a_leader_does_not_manage_a_board_of_no_team(self) -> None:
        t = team()
        s = squad(t)

        with pytest.raises(AccessChangeNotAllowed):
            set_board_visibility.execute(
                t.workspace_id, t.board_id, TEAM, team_id=s.team_id, actor=t.as_(s.leader)
            )

    def test_the_creator_gives_the_board_a_team_they_are_in(self) -> None:
        # Not an Owner, and not the board's team yet: the person's own team.
        ws = Workspace()
        ws.turn(on=True)
        creator = MembershipFactory.create(workspace_id=ws.id).user_id
        board = create_board.execute(ws.id, BoardData(name="Plans"), actor=Actor.person(creator))
        t = Team(ws.id, creator, creator, creator, board.id)
        s = squad(t)
        TeamMemberFactory.create(team_id=s.team_id, person_id=creator)

        changed = set_board_visibility.execute(
            ws.id, board.id, TEAM, team_id=s.team_id, actor=t.as_(creator)
        )

        [row] = [r for r in ws.rows() if r.event == "board.access_changed"]
        assert (changed, _shape(t)) == (True, (TEAM, s.team_id))
        assert row.payload["change"]["details"] == {
            "visibility": "team",
            "team": {"id": s.team_id, "name": "Growth"},
        }

    def test_the_creator_gives_only_a_team_they_are_in(self) -> None:
        t = team()
        s = squad(t)
        other = squad(team(), "Elsewhere")

        for team_id in (s.team_id, other.team_id):
            with pytest.raises(TeamNotAvailable):
                set_board_visibility.execute(
                    t.workspace_id, t.board_id, TEAM, team_id=team_id, actor=t.as_(t.creator)
                )

        assert _shape(t) == (WORKSPACE, None)

    def test_idempotent_the_same_team_twice_publishes_one_change(self) -> None:
        ws = Workspace()
        ws.turn(on=True)
        owner = MembershipFactory.create(workspace_id=ws.id, role=Role.OWNER).user_id
        board_id = ws.task.column.board_id
        t = Team(ws.id, owner, owner, owner, board_id)
        s = squad(t)

        results = [
            set_board_visibility.execute(
                ws.id, board_id, TEAM, team_id=s.team_id, actor=t.as_(owner)
            )
            for _ in range(2)
        ]

        [row] = ws.rows()
        assert results == [True, False]
        assert row.payload["change"]["details"] == {
            "visibility": "team",
            "team": {"id": s.team_id, "name": "Growth"},
        }

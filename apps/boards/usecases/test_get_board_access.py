import pytest

from apps.boards._access_helpers import Squad, Team, squad, team
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.exceptions import TeamNotAvailable
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import get_board_access, set_board_visibility
from apps.workspaces.domain.entities import Person
from apps.workspaces.factories import TeamMemberFactory


def _ids(people: tuple[Person, ...]) -> list[int]:
    return [person.id for person in people]


@pytest.mark.integration
@pytest.mark.django_db
class TestGetBoardAccess:
    def test_a_private_board_lists_members_owners_and_who_can_be_added(self) -> None:
        t = team(BoardVisibility.PRIVATE)

        access = get_board_access.execute(t.workspace_id, t.board_id, t.creator)

        assert access.visibility is BoardVisibility.PRIVATE
        assert (_ids(access.members), _ids(access.owners)) == ([t.creator], [t.owner])
        assert set(_ids(access.addable)) == {t.owner, t.member}
        assert (access.everyone, access.can_manage, access.owner_only) == (3, True, False)

    def test_going_private_would_leave_out_who_is_neither_member_nor_owner(self) -> None:
        t = team()

        access = get_board_access.execute(
            t.workspace_id, t.board_id, t.creator, to=(BoardVisibility.PRIVATE, None)
        )

        assert _ids(access.losing) == [t.member]
        assert get_board_access.execute(t.workspace_id, t.board_id, t.creator).losing == ()

    def test_a_member_who_did_not_create_it_only_reads(self) -> None:
        t = team()

        assert get_board_access.execute(t.workspace_id, t.board_id, t.member).can_manage is False

    def test_an_owner_off_a_private_board_sees_it_as_owner_only(self) -> None:
        t = team(BoardVisibility.PRIVATE)

        access = get_board_access.execute(t.workspace_id, t.board_id, t.owner)

        assert (access.can_manage, access.owner_only) == (True, True)

    def test_an_owner_on_the_board_is_not_owner_only(self) -> None:
        t = team(BoardVisibility.PRIVATE)
        board_access_gateway.add_member(t.board_id, t.owner)

        access = get_board_access.execute(t.workspace_id, t.board_id, t.owner)

        assert access.owner_only is False
        assert _ids(access.owners) == []


def _with_team(visibility: BoardVisibility) -> tuple[Team, Squad]:
    t = team()
    s = squad(t)
    set_board_visibility.execute(
        t.workspace_id, t.board_id, visibility, team_id=s.team_id, actor=t.as_(t.owner)
    )
    return t, s


@pytest.mark.integration
@pytest.mark.django_db
class TestTeams:
    """K398.4: the board's team on its Access page."""

    def test_a_team_board_lists_who_opens_it_through_the_team(self) -> None:
        t, s = _with_team(BoardVisibility.TEAM)

        access = get_board_access.execute(t.workspace_id, t.board_id, t.creator)

        assert access.team is not None and access.team.id == s.team_id
        assert {(o.person.id, o.is_leader) for o in access.via_team} == {
            (s.leader, True),
            (s.teammate, False),
        }
        assert _ids(access.owners) == [t.owner]

    def test_a_private_board_of_a_team_opens_to_its_leader_only(self) -> None:
        t, s = _with_team(BoardVisibility.PRIVATE)

        access = get_board_access.execute(t.workspace_id, t.board_id, t.creator)

        assert [(o.person.id, o.is_leader) for o in access.via_team] == [(s.leader, True)]

    def test_its_leader_manages_it_and_its_teammate_reads_it(self) -> None:
        t, s = _with_team(BoardVisibility.TEAM)

        leader = get_board_access.execute(t.workspace_id, t.board_id, s.leader)
        teammate = get_board_access.execute(t.workspace_id, t.board_id, s.teammate)

        assert (leader.can_manage, teammate.can_manage) == (True, False)

    def test_going_private_names_the_teammate_who_loses_it(self) -> None:
        # Request 464, default 8: the leader stays, the plain member goes.
        t, s = _with_team(BoardVisibility.TEAM)

        access = get_board_access.execute(
            t.workspace_id, t.board_id, t.creator, to=(BoardVisibility.PRIVATE, s.team_id)
        )

        assert _ids(access.losing) == [s.teammate]

    def test_going_to_a_team_names_everyone_outside_it(self) -> None:
        t = team()
        s = squad(t)

        access = get_board_access.execute(
            t.workspace_id, t.board_id, t.owner, to=(BoardVisibility.TEAM, s.team_id)
        )

        assert _ids(access.losing) == [t.member]

    def test_offers_an_owner_every_team_and_a_member_their_own(self) -> None:
        t = team()
        s = squad(t)
        squad(t, "Dev")

        owner = get_board_access.execute(t.workspace_id, t.board_id, t.owner)
        leader = get_board_access.execute(t.workspace_id, t.board_id, s.leader)
        creator = get_board_access.execute(t.workspace_id, t.board_id, t.creator)

        assert [c.name for c in owner.teams] == ["Dev", "Growth"]
        assert [c.name for c in leader.teams] == ["Growth"]
        assert creator.teams == ()

    def test_an_owner_who_leads_its_team_is_not_owner_only(self) -> None:
        t = team()
        s = squad(t)
        TeamMemberFactory.create(team_id=s.team_id, person_id=t.owner, is_leader=True)
        set_board_visibility.execute(
            t.workspace_id,
            t.board_id,
            BoardVisibility.PRIVATE,
            team_id=s.team_id,
            actor=t.as_(t.owner),
        )

        access = get_board_access.execute(t.workspace_id, t.board_id, t.owner)

        assert access.owner_only is False
        assert _ids(access.owners) == []

    def test_a_team_the_person_may_not_give_is_refused_before_any_list(self) -> None:
        t = team()
        s = squad(t)

        for team_id in (s.team_id, 999_999):
            with pytest.raises(TeamNotAvailable):
                get_board_access.execute(
                    t.workspace_id, t.board_id, t.creator, to=(BoardVisibility.TEAM, team_id)
                )

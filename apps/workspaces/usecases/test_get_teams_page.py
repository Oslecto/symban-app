import pytest

from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory
from apps.workspaces._teams_helpers import Crew, crew
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import TeamNotFound
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    WorkspaceFactory,
)
from apps.workspaces.usecases import get_teams_page


def _board(c: Crew, name: str, visibility: BoardVisibility) -> int:
    board = BoardFactory.create(
        workspace_id=c.workspace_id, name=name, visibility=visibility, team_id=c.team_id
    )
    return board.pk


@pytest.mark.integration
@pytest.mark.django_db
class TestGetTeamsPage:
    def test_lists_the_teams_and_shows_the_first_one(self) -> None:
        c = crew()
        dev = TeamFactory.create(workspace_id=c.workspace_id, name="Dev")
        TeamMemberFactory.create(team=dev, person_id=c.member)

        page = get_teams_page.execute(c.workspace_id, c.member)

        assert [(t.name, t.people) for t in page.teams] == [("Dev", 1), ("Growth", 2)]
        assert page.selected is not None
        assert page.selected.name == "Dev"
        assert page.is_owner is False

    def test_shows_the_people_their_leaders_and_their_other_teams(self) -> None:
        c = crew()
        dev = TeamFactory.create(workspace_id=c.workspace_id, name="Dev")
        TeamMemberFactory.create(team=dev, person_id=c.member)

        page = get_teams_page.execute(c.workspace_id, c.owner, c.team_id)

        assert page.selected is not None
        people = {p.person.id: (p.is_leader, p.also_in) for p in page.selected.people}
        assert people == {c.leader: (True, ()), c.member: (False, ("Dev",))}
        assert {p.id for p in page.selected.addable} == {c.owner, c.outsider}
        growth = next(t for t in page.teams if t.id == c.team_id)
        assert len(growth.leaders) == 1

    @pytest.mark.parametrize(
        ("who", "manages"), [("owner", True), ("leader", True), ("member", False)]
    )
    def test_owners_and_leaders_manage_the_people(self, who: str, manages: bool) -> None:
        c = crew()

        page = get_teams_page.execute(c.workspace_id, getattr(c, who), c.team_id)

        assert page.selected is not None
        assert page.selected.can_manage is manages
        assert page.is_owner is (who == "owner")

    def test_lists_and_counts_only_the_team_boards_the_person_opens(self) -> None:
        # A private board of the team opens to its leaders only (request
        # 464, default 1): a plain member never reads its name here.
        c = crew()
        ads = _board(c, "Ads", BoardVisibility.TEAM)
        notes = _board(c, "Notes", BoardVisibility.PRIVATE)

        member = get_teams_page.execute(c.workspace_id, c.member, c.team_id)
        leader = get_teams_page.execute(c.workspace_id, c.leader, c.team_id)

        assert member.selected is not None and leader.selected is not None
        assert [b.id for b in member.selected.boards] == [ads]
        assert [b.id for b in leader.selected.boards] == [ads, notes]
        assert [t.boards for t in member.teams] == [1]
        assert [t.boards for t in leader.teams] == [2]

    def test_no_teams_yet(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        owner = MembershipFactory.create(workspace_id=workspace_id, role=Role.OWNER).user_id

        page = get_teams_page.execute(workspace_id, owner)

        assert (page.teams, page.selected, page.is_owner) == ((), None, True)

    def test_a_team_of_another_workspace_is_not_found(self) -> None:
        c, other = crew(), crew()

        with pytest.raises(TeamNotFound):
            get_teams_page.execute(c.workspace_id, c.owner, other.team_id)

import pytest

from apps.workspaces._teams_helpers import crew
from apps.workspaces.domain.teams import MemberTeam
from apps.workspaces.factories import TeamFactory, TeamMemberFactory
from apps.workspaces.usecases import list_member_teams


@pytest.mark.integration
@pytest.mark.django_db
class TestListMemberTeams:
    def test_each_persons_teams_by_name_with_the_leader_mark(self) -> None:
        c = crew()
        dev = TeamFactory.create(workspace_id=c.workspace_id, name="Dev")
        TeamMemberFactory.create(team=dev, person_id=c.member, is_leader=True)
        crew()

        teams = list_member_teams.execute(c.workspace_id)

        assert teams == {
            c.leader: (MemberTeam("Growth", is_leader=True),),
            c.member: (MemberTeam("Dev", is_leader=True), MemberTeam("Growth", is_leader=False)),
        }

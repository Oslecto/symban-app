import pytest
from pytest_django import DjangoAssertNumQueries

from apps.tasks.usecases import can_read_reports
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    UserFactory,
)
from apps.workspaces.gateways import membership_gateway


@pytest.mark.integration
@pytest.mark.django_db
class TestCanReadReports:
    def test_a_workspace_owner_does(self) -> None:
        owner = MembershipFactory.create(role=Role.OWNER)

        assert can_read_reports.execute(owner.user_id) is True

    def test_a_member_does(self) -> None:
        member = MembershipFactory.create(role=Role.MEMBER)

        assert can_read_reports.execute(member.user_id) is True

    def test_a_team_leader_does(self) -> None:
        leader = MembershipFactory.create(role=Role.MEMBER)
        team = TeamFactory.create(workspace_id=leader.workspace_id)
        TeamMemberFactory.create(team=team, person_id=leader.user_id, is_leader=True)

        assert can_read_reports.execute(leader.user_id) is True

    def test_someone_with_no_workspace_does_not_and_gets_none(self) -> None:
        user = UserFactory.create()

        assert can_read_reports.execute(user.pk) is False
        assert membership_gateway.find_workspace_of(user.pk) is None

    def test_one_query(self, django_assert_num_queries: DjangoAssertNumQueries) -> None:
        owner = MembershipFactory.create(role=Role.OWNER)

        with django_assert_num_queries(1):
            assert can_read_reports.execute(owner.user_id) is True

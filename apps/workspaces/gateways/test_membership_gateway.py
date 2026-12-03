import pytest
from django.contrib.auth import get_user_model
from django.db import transaction
from pytest_django import DjangoAssertNumQueries

from apps.boards.factories import BoardFactory
from apps.workspaces.domain.acceptance import CurrentWorkspace
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    UserFactory,
    WorkspaceFactory,
)
from apps.workspaces.gateways import membership_gateway
from apps.workspaces.models import Membership, Workspace


@pytest.mark.integration
@pytest.mark.django_db
class TestListMembers:
    def test_returns_the_users_of_that_workspace_only(self) -> None:
        workspace, other = WorkspaceFactory.create(), WorkspaceFactory.create()
        ana = MembershipFactory.create(workspace=workspace).user
        bruno = MembershipFactory.create(workspace=workspace).user
        MembershipFactory.create(workspace=other)

        members = membership_gateway.list_members(workspace.id)

        assert [m.user.pk for m in members] == [ana.pk, bruno.pk]

    def test_returns_nothing_for_an_empty_workspace(self) -> None:
        assert membership_gateway.list_members(WorkspaceFactory.create().id) == []

    def test_reads_in_one_query(self, django_assert_num_queries: DjangoAssertNumQueries) -> None:
        workspace = WorkspaceFactory.create()
        MembershipFactory.create_batch(3, workspace=workspace)

        with django_assert_num_queries(1):
            members = membership_gateway.list_members(workspace.id)
            emails = [m.user.email for m in members]

        assert len(emails) == 3


@pytest.mark.integration
@pytest.mark.django_db
class TestFindWorkspaceOf:
    def test_returns_the_workspace_of_the_person(self) -> None:
        membership = MembershipFactory.create()

        assert membership_gateway.find_workspace_of(membership.user.pk) == membership.workspace

    def test_returns_none_for_a_person_without_one(self) -> None:
        assert membership_gateway.find_workspace_of(UserFactory.create().pk) is None


@pytest.mark.integration
@pytest.mark.django_db
class TestCreatePersonalWorkspace:
    def test_creates_the_workspace_with_the_person_as_member(self) -> None:
        user = UserFactory.create()

        workspace = membership_gateway.create_personal_workspace(user.pk, "Ana's workspace")

        assert Workspace.objects.get(pk=workspace.pk).name == "Ana's workspace"
        membership = Membership.objects.get(user=user)
        assert (membership.workspace_id, membership.role) == (workspace.pk, "owner")

    def test_returns_the_existing_one_when_the_person_already_has_one(self) -> None:
        # Two first requests of a new person can both see "no workspace" and
        # both create. The loser must get the winner's workspace back and
        # leave no orphan row behind.
        user = UserFactory.create()
        first = membership_gateway.create_personal_workspace(user.pk, "First")

        second = membership_gateway.create_personal_workspace(user.pk, "Second")

        assert second == first
        assert list(Workspace.objects.values_list("name", flat=True)) == ["First"]
        assert Membership.objects.filter(user=user).count() == 1

    def test_keeps_the_outer_transaction_usable_after_losing_the_race(self) -> None:
        user = UserFactory.create()
        membership_gateway.create_personal_workspace(user.pk, "First")

        with transaction.atomic():
            membership_gateway.create_personal_workspace(user.pk, "Second")
            other = UserFactory.create()

        assert Membership.objects.filter(user=other).count() == 0
        assert get_user_model().objects.filter(pk=other.pk).exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestLockMembers:
    def test_returns_the_memberships_of_that_workspace_only(self) -> None:
        workspace = WorkspaceFactory.create()
        first = MembershipFactory.create(workspace=workspace, role="owner")
        second = MembershipFactory.create(workspace=workspace)
        MembershipFactory.create()

        with transaction.atomic():
            locked = membership_gateway.lock_members(workspace.id)

        assert [(m.pk, m.role, m.user.pk) for m in locked] == [
            (first.pk, "owner", first.user.pk),
            (second.pk, "member", second.user.pk),
        ]


@pytest.mark.integration
@pytest.mark.django_db
class TestSetRole:
    def test_stores_the_role_and_counts_the_change(self) -> None:
        membership = MembershipFactory.create()
        untouched = MembershipFactory.create()

        first = membership_gateway.set_role(membership.pk, Role.OWNER)
        second = membership_gateway.set_role(membership.pk, Role.MEMBER)

        membership.refresh_from_db()
        assert (first, second, membership.role, membership.revision) == (1, 2, "member", 2)
        untouched.refresh_from_db()
        assert (untouched.role, untouched.revision) == ("member", 0)


@pytest.mark.integration
@pytest.mark.django_db
class TestRemove:
    def test_deletes_the_membership_and_keeps_the_person(self) -> None:
        membership = MembershipFactory.create()
        kept = MembershipFactory.create(workspace=membership.workspace)

        membership_gateway.remove(membership.pk)

        assert list(Membership.objects.values_list("pk", flat=True)) == [kept.pk]
        assert get_user_model().objects.filter(pk=membership.user.pk).exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestCurrentWorkspace:
    def test_none_without_a_workspace(self) -> None:
        assert membership_gateway.current_workspace(UserFactory.create().pk) is None

    def test_counts_every_board_and_person_of_it(self) -> None:
        mine = MembershipFactory.create(role=Role.OWNER, workspace__name="Ana's")
        MembershipFactory.create(workspace=mine.workspace)
        BoardFactory.create_batch(3, workspace=mine.workspace)
        BoardFactory.create()

        current = membership_gateway.current_workspace(mine.user_id)

        assert current == CurrentWorkspace(id=mine.workspace_id, name="Ana's", boards=3, members=2)


@pytest.mark.integration
@pytest.mark.django_db
class TestJoinAndDeleteWorkspace:
    def test_join_makes_a_membership_with_the_role(self) -> None:
        user = UserFactory.create()
        workspace = WorkspaceFactory.create()

        membership_gateway.join(user.pk, workspace.pk, Role.OWNER)

        assert list(Membership.objects.values_list("user_id", "workspace_id", "role")) == [
            (user.pk, workspace.pk, "owner")
        ]

    def test_delete_workspace_takes_its_membership_with_it(self) -> None:
        mine = MembershipFactory.create(role=Role.OWNER)
        other = MembershipFactory.create()

        membership_gateway.delete_workspace(mine.workspace_id)

        assert list(Workspace.objects.values_list("pk", flat=True)) == [other.workspace_id]
        assert list(Membership.objects.values_list("pk", flat=True)) == [other.pk]


@pytest.mark.integration
@pytest.mark.django_db
class TestMentionsSeenUntil:
    def test_none_before_the_first_look_and_for_a_non_member(self) -> None:
        membership = MembershipFactory.create()

        assert (
            membership_gateway.mentions_seen_until(membership.workspace_id, membership.user_id)
            is None
        )
        assert (
            membership_gateway.mentions_seen_until(WorkspaceFactory.create().id, membership.user_id)
            is None
        )

    def test_advance_only_moves_forward(self) -> None:
        membership = MembershipFactory.create()
        workspace_id, person_id = membership.workspace_id, membership.user_id

        moved = [
            membership_gateway.advance_mentions_seen(workspace_id, person_id, until)
            for until in (5, 9, 9, 7)
        ]

        assert moved == [True, True, False, False]
        assert membership_gateway.mentions_seen_until(workspace_id, person_id) == 9

    def test_advance_touches_only_that_membership(self) -> None:
        membership = MembershipFactory.create()
        other = MembershipFactory.create(workspace=membership.workspace)

        membership_gateway.advance_mentions_seen(membership.workspace_id, membership.user_id, 4)

        other.refresh_from_db()
        assert other.mentions_seen_until is None
        assert (
            membership_gateway.advance_mentions_seen(
                WorkspaceFactory.create().id, membership.user_id, 8
            )
            is False
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestWorkspaceName:
    def test_returns_the_workspaces_current_name(self) -> None:
        workspace = WorkspaceFactory.create(name="Acme")
        WorkspaceFactory.create(name="Other")

        assert membership_gateway.workspace_name(workspace.id) == "Acme"


@pytest.mark.integration
@pytest.mark.django_db
class TestOldestOwnerId:
    def test_returns_the_owner_who_joined_first(self) -> None:
        workspace = WorkspaceFactory.create()
        MembershipFactory.create(workspace=workspace, role=Role.MEMBER)
        first = MembershipFactory.create(workspace=workspace, role=Role.OWNER)
        MembershipFactory.create(workspace=workspace, role=Role.OWNER)
        MembershipFactory.create(workspace=WorkspaceFactory.create(), role=Role.OWNER)

        assert membership_gateway.oldest_owner_id(workspace.id) == first.user_id

    def test_returns_none_for_a_workspace_without_an_owner(self) -> None:
        workspace = WorkspaceFactory.create()
        MembershipFactory.create(workspace=workspace, role=Role.MEMBER)

        assert membership_gateway.oldest_owner_id(workspace.id) is None


@pytest.mark.integration
@pytest.mark.django_db
class TestRoleAndLeadership:
    def test_the_role_in_their_workspace(self) -> None:
        owner = MembershipFactory.create(role=Role.OWNER)
        member = MembershipFactory.create(role=Role.MEMBER)

        assert membership_gateway.role_and_leadership(owner.user_id) == (Role.OWNER, False)
        assert membership_gateway.role_and_leadership(member.user_id) == (Role.MEMBER, False)

    def test_whether_they_lead_a_team_of_it(self) -> None:
        member = MembershipFactory.create(role=Role.MEMBER)
        team = TeamFactory.create(workspace_id=member.workspace_id)
        TeamMemberFactory.create(team=team, person_id=member.user_id, is_leader=True)

        assert membership_gateway.role_and_leadership(member.user_id) == (Role.MEMBER, True)

    def test_a_plain_team_member_or_another_workspaces_team_is_not_leading(self) -> None:
        member = MembershipFactory.create(role=Role.MEMBER)
        TeamMemberFactory.create(
            team=TeamFactory.create(workspace_id=member.workspace_id), person_id=member.user_id
        )
        # A stale row: a team of a workspace the person is no longer in.
        TeamMemberFactory.create(person_id=member.user_id, is_leader=True)

        assert membership_gateway.role_and_leadership(member.user_id) == (Role.MEMBER, False)

    def test_only_in_the_workspace_given(self) -> None:
        owner = MembershipFactory.create(role=Role.OWNER)

        assert membership_gateway.role_and_leadership(owner.user_id, owner.workspace_id) == (
            Role.OWNER,
            False,
        )
        assert membership_gateway.role_and_leadership(owner.user_id, 999_999) is None

    def test_none_without_a_workspace_and_creates_none(
        self, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        user = UserFactory.create()

        with django_assert_num_queries(1):
            assert membership_gateway.role_and_leadership(user.pk) is None
        assert membership_gateway.find_workspace_of(user.pk) is None

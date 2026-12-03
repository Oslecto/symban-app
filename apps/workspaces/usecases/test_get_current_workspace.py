import pytest
from pytest_django import DjangoAssertNumQueries

from apps.workspaces.domain.people import build_person
from apps.workspaces.factories import MembershipFactory, UserFactory
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.usecases import get_current_workspace


@pytest.mark.integration
@pytest.mark.django_db
class TestGetCurrentWorkspace:
    def test_returns_the_workspace_the_person_belongs_to(self) -> None:
        membership = MembershipFactory.create(workspace__name="Sales")
        person = build_person(membership.user.pk, "", "", membership.user.username)

        workspace = get_current_workspace.execute(person)

        assert workspace.pk == membership.workspace.pk
        assert Workspace.objects.count() == 1

    def test_reads_without_writing_once_the_person_has_one(
        self, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        # Runs on every signed-in request: one SELECT, no savepoint, no INSERT.
        membership = MembershipFactory.create()
        person = build_person(membership.user.pk, "", "", membership.user.username)

        with django_assert_num_queries(1):
            get_current_workspace.execute(person)

    def test_creates_a_personal_workspace_the_first_time(self) -> None:
        user = UserFactory.create(first_name="Ana", last_name="Example")
        person = build_person(user.pk, user.first_name, user.last_name, user.username)

        workspace = get_current_workspace.execute(person)

        assert Workspace.objects.get(pk=workspace.pk).name == "Ana Example's workspace"
        assert Membership.objects.get(user=user).workspace_id == workspace.pk

    def test_idempotent_second_call_returns_the_same_workspace(self) -> None:
        user = UserFactory.create()
        person = build_person(user.pk, "", "", user.username)

        first = get_current_workspace.execute(person)
        second = get_current_workspace.execute(person)

        assert second.pk == first.pk
        assert Workspace.objects.count() == 1
        assert Membership.objects.filter(user=user).count() == 1

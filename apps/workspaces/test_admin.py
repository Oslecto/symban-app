import pytest
from django.test import Client

from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from apps.workspaces.models import Membership


# The admin is the invite flow for the MVP: staff attach a user to a workspace.
@pytest.mark.integration
@pytest.mark.django_db
class TestMembershipAdmin:
    def test_adds_a_person_to_a_workspace(self, admin_client: Client) -> None:
        workspace, user = WorkspaceFactory.create(), UserFactory.create()

        response = admin_client.post(
            "/admin/workspaces/membership/add/",
            {"user": user.pk, "workspace": workspace.pk, "role": "member"},
        )

        assert response.status_code == 302
        membership = Membership.objects.get(user=user)
        assert (membership.workspace_id, membership.role) == (workspace.pk, "member")

    def test_refuses_a_second_workspace_for_the_same_person(self, admin_client: Client) -> None:
        membership = MembershipFactory.create()

        response = admin_client.post(
            "/admin/workspaces/membership/add/",
            {
                "user": membership.user.pk,
                "workspace": WorkspaceFactory.create().pk,
                "role": "member",
            },
        )

        assert response.status_code == 200
        assert b"Membership with this User already exists." in response.content
        assert Membership.objects.filter(user=membership.user).count() == 1

    def test_lists_workspaces_with_their_members(self, admin_client: Client) -> None:
        membership = MembershipFactory.create(workspace=WorkspaceFactory.create(name="Sales"))

        response = admin_client.get(
            f"/admin/workspaces/workspace/{membership.workspace.pk}/change/"
        )

        assert response.status_code == 200
        assert membership.user.username.encode() in response.content

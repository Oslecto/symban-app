from uuid import uuid4

import pytest

from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_access_gateway
from apps.workspaces.domain.entities import Member, Person, Role
from apps.workspaces.domain.people import avatar_color
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from apps.workspaces.usecases import list_members


@pytest.mark.integration
@pytest.mark.django_db
class TestListMembers:
    def test_returns_the_members_of_the_workspace(self) -> None:
        workspace = WorkspaceFactory.create()
        user = UserFactory.create(
            username="ana", first_name="Ana", last_name="Example", email="ana@example.com"
        )
        membership = MembershipFactory.create(user=user, workspace=workspace, role="owner")

        members = list_members.execute(workspace.id)

        assert members == [
            Member(
                person=Person(
                    id=user.pk,
                    display_name="Ana Example",
                    initials="AE",
                    color=avatar_color(user.pk),
                ),
                email="ana@example.com",
                role=Role.OWNER,
                joined_at=membership.joined_at,
            )
        ]

    def test_reads_each_members_photo(self) -> None:
        # K219.4: a mention chip shows it.
        workspace = WorkspaceFactory.create()
        photo = uuid4()
        MembershipFactory.create(workspace=workspace, image_id=photo)
        MembershipFactory.create(workspace=workspace)

        members = list_members.execute(workspace.id)

        assert sorted((m.image_id for m in members), key=str) == sorted([photo, None], key=str)

    def test_reads_the_role_of_each_member(self) -> None:
        workspace = WorkspaceFactory.create()
        MembershipFactory.create(workspace=workspace, user=UserFactory.create(username="a"))
        MembershipFactory.create(
            workspace=workspace, user=UserFactory.create(username="b"), role="owner"
        )

        members = list_members.execute(workspace.id)

        assert [(m.person.display_name, m.role) for m in members] == [
            ("a", Role.MEMBER),
            ("b", Role.OWNER),
        ]

    def test_leaves_out_people_of_other_workspaces(self) -> None:
        workspace, other = WorkspaceFactory.create(), WorkspaceFactory.create()
        MembershipFactory.create(workspace=workspace, user=UserFactory.create(username="ana"))
        MembershipFactory.create(workspace=other, user=UserFactory.create(username="bruno"))

        members = list_members.execute(workspace.id)

        assert [m.person.display_name for m in members] == ["ana"]

    def test_sorts_by_display_name_ignoring_case(self) -> None:
        workspace = WorkspaceFactory.create()
        for first_name in ["carla", "Bruno", "Ana"]:
            MembershipFactory.create(
                workspace=workspace, user=UserFactory.create(first_name=first_name)
            )

        members = list_members.execute(workspace.id)

        assert [m.person.display_name for m in members] == ["Ana", "Bruno", "carla"]

    def test_with_a_board_lists_only_the_people_who_open_it(self) -> None:
        # K412: the people a task of the board can be assigned or mention.
        workspace = WorkspaceFactory.create()
        board = BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)
        member = MembershipFactory.create(workspace=workspace, user__username="member").user
        owner = MembershipFactory.create(
            workspace=workspace, user__username="owner", role="owner"
        ).user
        MembershipFactory.create(workspace=workspace, user__username="no access")
        board_access_gateway.add_member(board.id, member.pk)

        members = list_members.execute(workspace.id, board_id=board.id)

        assert [m.person.id for m in members] == [member.pk, owner.pk]

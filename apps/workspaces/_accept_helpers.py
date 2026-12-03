"""Builders shared by the accept-invitation tests (K141.3)."""

from django.contrib.auth.models import User

from apps.boards.factories import BoardFactory
from apps.workspaces._invitations_helpers import an_invitation, token_of
from apps.workspaces._members_helpers import People
from apps.workspaces.domain.entities import Person, Role
from apps.workspaces.domain.people import build_person
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from apps.workspaces.models import Invitation, Membership, Workspace

INVITED = "ana@example.com"


class Invited(People):
    """A workspace with people and a webhook (People), and a pending
    invitation to it for INVITED."""

    def __init__(self, role: Role = Role.MEMBER) -> None:
        super().__init__()
        self.invitation = an_invitation(self.id, self.owner.id, INVITED, role)
        self.token = token_of(self.invitation)

    def accepted(self) -> list[dict[str, object]]:
        """The payload of each invitation.accepted delivery."""
        return [r.payload for r in self.rows() if r.event == "invitation.accepted"]


def a_user(email: str = INVITED, first_name: str = "Ana") -> User:
    return UserFactory.create(email=email, first_name=first_name)


def person_of(user: User) -> Person:
    return build_person(user.pk, user.first_name, user.last_name, user.get_username())


def own_workspace(user: User, *, boards: int = 0, others: int = 0) -> Workspace:
    """A workspace the user owns, with `boards` boards and `others` more
    people."""
    workspace = WorkspaceFactory.create(name=f"{user.first_name}'s workspace")
    MembershipFactory.create(user=user, workspace=workspace, role=Role.OWNER)
    for _ in range(boards):
        BoardFactory.create(workspace=workspace)
    for _ in range(others):
        MembershipFactory.create(workspace=workspace)
    return workspace


def membership_of(user: User) -> tuple[int, str] | None:
    """(workspace id, role) of the user's membership, None without one."""
    row = Membership.objects.filter(user=user).values_list("workspace_id", "role").first()
    return row


def status_of(invitation: Invitation) -> str:
    return Invitation.objects.values_list("status", flat=True).get(pk=invitation.pk)


def workspace_exists(workspace_id: int) -> bool:
    return Workspace.objects.filter(pk=workspace_id).exists()

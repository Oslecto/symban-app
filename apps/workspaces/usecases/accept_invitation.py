from django.db import transaction
from django.utils.timezone import now

from apps.workspaces.domain.acceptance import (
    AcceptScreen,
    check_can_accept,
    signed_in_screen,
)
from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.exceptions import InvitationUnusable
from apps.workspaces.gateways import invitation_gateway, membership_gateway, person_gateway
from apps.workspaces.usecases import _invitations
from core.user_action import user_action


@user_action(ui_only=True)
def execute(token: str, person: Person) -> str:
    """The signed-in `person` accepts the invitation of `token` (K141.3)
    and becomes a member of its workspace with its role; returns the
    workspace's name. Their current workspace, empty and theirs alone, is
    deleted (approval #56). Published as `invitation.accepted`.

    Single use: the invitation goes from pending to accepted by
    compare-and-set in the same transaction as the membership, so a
    replay, a second tab or a race gets InvitationUnusable and nothing
    else changes. A refusal (WrongAccount, WorkspaceNotEmpty,
    AlreadyMember) rolls the whole transaction back: the invitation stays
    pending for when the reason is gone.

    UI-only (ADR-001, "Workspace people"). Also raises InvitationUnusable
    for a wrong, expired, revoked or replaced link.
    """
    with transaction.atomic():
        # One person's accepts (of different invitations) run one after the
        # other, so the second sees the membership the first made.
        email = person_gateway.lock(person.id).email
        invitation = invitation_gateway.take(token, now())
        if invitation is None:
            raise InvitationUnusable()
        current = membership_gateway.current_workspace(person.id)
        screen = signed_in_screen(invitation.email, invitation.workspace_id, email, current)
        check_can_accept(screen)
        if current is not None and screen is AcceptScreen.JOIN_LEAVING_EMPTY:
            membership_gateway.delete_workspace(current.id)
        _invitations.join(person.id, invitation)
        return invitation.workspace.name

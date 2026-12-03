from django.db import transaction
from django.utils.timezone import now

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import InvitationNotFound
from apps.workspaces.domain.invitations import InvitationStatus
from apps.workspaces.domain.roles import check_can_manage
from apps.workspaces.gateways import invitation_gateway, membership_gateway, queue_gateway
from apps.workspaces.usecases import _invitations
from apps.workspaces.usecases._members import owner_ids
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, invitation_id: int, *, actor: Actor) -> str:
    """Send a pending invitation again (K141.2) and return its email.

    A new link: a new token (the one already emailed stops working) and a
    fresh seven days, also for an expired invitation. Each Resend is a new
    email by design, so it is not a no-op when repeated. Published as
    `invitation.resent`.

    UI-only (ADR-001, "Workspace people"). Raises NotAnOwner (also for an
    agent), InvitationNotFound (also another workspace's, or one no longer
    pending) or TooManyInvitations.
    """
    with transaction.atomic():
        check_can_manage(actor, owner_ids(membership_gateway.lock_members(workspace_id)))
        invitation = invitation_gateway.get_in_workspace(workspace_id, invitation_id)
        if invitation.status != InvitationStatus.PENDING:
            raise InvitationNotFound()
        _invitations.reserve_send(workspace_id, actor.id, now())
        role = Role(invitation.role)
        version = invitation_gateway.rotate(invitation.pk, now())
        queue_gateway.enqueue_invitation_email(invitation.pk)
        _invitations.publish(
            actor,
            DispatchEvent.INVITATION_RESENT,
            workspace_id,
            invitation.pk,
            role=role,
            version=version,
        )
        return invitation.email

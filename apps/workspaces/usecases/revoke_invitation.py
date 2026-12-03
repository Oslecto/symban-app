from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import InvitationNotFound
from apps.workspaces.domain.invitations import InvitationStatus
from apps.workspaces.domain.roles import check_can_manage
from apps.workspaces.gateways import invitation_gateway, membership_gateway
from apps.workspaces.usecases import _invitations
from apps.workspaces.usecases._members import owner_ids
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, invitation_id: int, *, actor: Actor) -> str:
    """Revoke a pending invitation (K141.2) and return its email: its link
    stops working at once. A job still queued for it sends nothing.

    Mirror state: revoking a revoked invitation changes and publishes
    nothing, so a repeated submit is safe. Published as
    `invitation.revoked`.

    UI-only (ADR-001, "Workspace people"). Raises NotAnOwner (also for an
    agent) or InvitationNotFound (also another workspace's, or one already
    accepted).
    """
    with transaction.atomic():
        check_can_manage(actor, owner_ids(membership_gateway.lock_members(workspace_id)))
        invitation = invitation_gateway.get_in_workspace(workspace_id, invitation_id)
        if invitation.status == InvitationStatus.REVOKED:
            return invitation.email
        if invitation.status != InvitationStatus.PENDING:
            raise InvitationNotFound()
        invitation_gateway.revoke(invitation.pk)
        _invitations.publish(
            actor,
            DispatchEvent.INVITATION_REVOKED,
            workspace_id,
            invitation.pk,
            role=Role(invitation.role),
            version=invitation.version,
        )
        return invitation.email

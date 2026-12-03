from django.utils.timezone import now

from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.invitations import PendingInvitation, is_expired
from apps.workspaces.gateways import invitation_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Workspace people"): invitations name people's email
# addresses, which agents do not see.
@user_action(ui_only=True)
def execute(workspace_id: int) -> list[PendingInvitation]:
    """The workspace's pending invitations, newest first, each saying
    whether it has expired (Resend gives it seven more days). Read-only."""
    current = now()
    return [
        PendingInvitation(
            id=invitation.pk,
            email=invitation.email,
            role=Role(invitation.role),
            expires_at=invitation.expires_at,
            expired=is_expired(invitation.expires_at, current),
        )
        for invitation in invitation_gateway.list_pending(workspace_id)
    ]

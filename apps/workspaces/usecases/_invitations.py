"""What every change to an invitation publishes (K141.2): one place for
the subject and details of the `invitation.*` webhook events, how
accepting one makes the member (K141.3), and the sending quota (K145)."""

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.conf import settings

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import TooManyInvitations
from apps.workspaces.domain.invitations import InvitationQuota, quota_exceeded
from apps.workspaces.gateways import invitation_gateway, membership_gateway

if TYPE_CHECKING:
    from apps.workspaces.models import Invitation


def publish(
    actor: Actor,
    event: DispatchEvent,
    workspace_id: int,
    invitation_id: int,
    *,
    role: Role,
    version: int,
    hint: McpHint | None = None,
) -> None:
    """Tell the workspace's manager agent. Never the email: agents do not
    see people's addresses (`list_people` has none), so the subject is
    named by the role it gives."""
    publish_change.execute(
        actor,
        event,
        workspace_id,
        Subject(kind=SubjectKind.INVITATION, id=invitation_id, name=f"{role.label} invitation"),
        revision=version,
        details={"role": role.value},
        hint=hint,
    )


def reserve_send(workspace_id: int, owner_id: int, at: datetime) -> None:
    """Count this email against the owner and the workspace (K145).

    The caller holds the workspace's member locks, so two invites there
    cannot both pass the same last slot. Raises TooManyInvitations. Call
    before creating or rotating: a refusal must leave the current link
    alone.
    """
    counts = invitation_gateway.count_sends(
        workspace_id, owner_id, at - timedelta(hours=1), at - timedelta(days=1)
    )
    owner = InvitationQuota(
        settings.INVITATION_OWNER_MAX_PER_HOUR, settings.INVITATION_OWNER_MAX_PER_DAY
    )
    workspace = InvitationQuota(
        settings.INVITATION_WORKSPACE_MAX_PER_HOUR, settings.INVITATION_WORKSPACE_MAX_PER_DAY
    )
    if quota_exceeded(counts, owner, workspace):
        raise TooManyInvitations()
    invitation_gateway.record_send(workspace_id, owner_id)


def join(user_id: int, invitation: "Invitation") -> None:
    """Make the person a member with the invitation's role and publish
    `invitation.accepted`, the person as the actor. Inside the accepting
    use case's transaction, after it took the invitation."""
    role = Role(invitation.role)
    membership_gateway.join(user_id, invitation.workspace_id, role)
    publish(
        Actor.person(user_id),
        DispatchEvent.INVITATION_ACCEPTED,
        invitation.workspace_id,
        invitation.pk,
        role=role,
        version=invitation.version,
        hint=McpHint(tool="list_people", arguments={}),
    )

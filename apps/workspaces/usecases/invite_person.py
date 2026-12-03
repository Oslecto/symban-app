from django.db import transaction
from django.utils.timezone import now

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import TooManyInvitations
from apps.workspaces.domain.invitations import (
    InviteOutcome,
    InviteResult,
    classify_invites,
    split_invite_emails,
)
from apps.workspaces.domain.roles import check_can_manage
from apps.workspaces.gateways import invitation_gateway, membership_gateway, queue_gateway
from apps.workspaces.usecases import _invitations
from apps.workspaces.usecases._members import owner_ids
from core.user_action import user_action


@user_action(ui_only=True)
def execute(
    workspace_id: int, emails: str, role: Role = Role.MEMBER, *, actor: Actor
) -> tuple[InviteResult, ...]:
    """Invite each address of a pasted list (K141.2, K437) with `role`, and
    say what happened to each, in the list's order. The emails go out from
    the worker (send_invitation_email).

    One address never blocks the others: an invalid one, a member of this
    workspace or one with a pending invitation is only reported. A pending
    invitation is not resent (Resend does that), so pasting the same list
    again sends nothing new. When the sending quota (K145) runs out, the
    rest of the list is LIMITED.

    Only this workspace's members are told apart, whom the owner sees on
    the same page: nothing here looks other accounts up, so the answer
    tells nobody who else uses Symban. Each invitation is published as
    `invitation.sent`.

    UI-only (ADR-001, "Workspace people"). Raises NotAnOwner (also for an
    agent, or a person of another workspace), BlankInviteEmail or
    TooManyInviteEmails.
    """
    addresses = split_invite_emails(emails)
    with transaction.atomic():
        # Locks the members: two invites of one workspace run one after the
        # other, so the second sees the first's pending invitations and its
        # place in the sending quota.
        memberships = membership_gateway.lock_members(workspace_id)
        check_can_manage(actor, owner_ids(memberships))
        planned = classify_invites(
            addresses,
            members=frozenset(m.user.email.lower() for m in memberships),
            pending=invitation_gateway.pending_emails(workspace_id, addresses),
        )
        return tuple(_send(workspace_id, result, role, actor) for result in planned)


def _send(workspace_id: int, result: InviteResult, role: Role, actor: Actor) -> InviteResult:
    if result.outcome is not InviteOutcome.INVITED:
        return result
    try:
        _invitations.reserve_send(workspace_id, actor.id, now())
    except TooManyInvitations:
        # The quota only counts what was asked for, so it will not free up
        # within this request: every later address is LIMITED too.
        return InviteResult(result.email, InviteOutcome.LIMITED)
    invitation_id = invitation_gateway.create(workspace_id, result.email, role, actor.id, now())
    queue_gateway.enqueue_invitation_email(invitation_id)
    _invitations.publish(
        actor, DispatchEvent.INVITATION_SENT, workspace_id, invitation_id, role=role, version=1
    )
    return result

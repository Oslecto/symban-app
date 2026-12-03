"""Builders and readers shared by the invitation tests (K141.2)."""

from datetime import timedelta
from typing import Any

from django.utils.timezone import now

from apps.workspaces.domain.entities import Role
from apps.workspaces.gateways import invitation_gateway
from apps.workspaces.models import Invitation, InvitationSend


def an_invitation(
    workspace_id: int, invited_by_id: int, email: str = "ana@example.com", role: Role = Role.MEMBER
) -> Invitation:
    """A pending invitation as the invite use case stores it, without its
    job or webhook event."""
    pk = invitation_gateway.create(workspace_id, email, role, invited_by_id, now())
    return Invitation.objects.get(pk=pk)


def reload(invitation: Invitation) -> Invitation:
    return Invitation.objects.get(pk=invitation.pk)


def token_of(invitation: Invitation) -> str:
    """The token in the invitation's current link."""
    return invitation_gateway.link_for(reload(invitation)).rstrip("/").rsplit("/", 1)[1]


def set_fields(invitation: Invitation, **fields: Any) -> None:
    """Move an invitation straight to a state (accepted, an email or role
    no invite gives) or into the past, instead of going through the use
    cases or mocking the clock. Any: model field values."""
    Invitation.objects.filter(pk=invitation.pk).update(**fields)


def expire(invitation: Invitation) -> None:
    set_fields(invitation, expires_at=now() - timedelta(seconds=1))


def all_invitations() -> list[Invitation]:
    return list(Invitation.objects.order_by("pk"))


def age_sends(workspace_id: int, *, by: timedelta) -> None:
    """Move this workspace's quota rows into the past, so a test can slide
    a window without mocking the clock."""
    InvitationSend.objects.filter(workspace_id=workspace_id).update(created_at=now() - by)


def jobs(callbacks: list[Any]) -> int:
    """How many invitation emails a transaction queued, from its on_commit
    callbacks (a webhook delivery queues its own next to it). Any: the
    callables pytest-django captured."""
    return sum("enqueue_invitation_email" in c.__qualname__ for c in callbacks)

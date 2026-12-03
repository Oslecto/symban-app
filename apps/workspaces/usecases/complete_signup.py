from datetime import datetime
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.timezone import now

from apps.analytics.domain.signups import SignupCompletion, SignupMethod
from apps.analytics.usecases import record_signup_completed
from apps.lifecycle.usecases import record_signup_event
from apps.workspaces.domain.exceptions import InvitationUnusable, SignupLinkUnusable
from apps.workspaces.domain.people import display_name
from apps.workspaces.domain.signup import username_for
from apps.workspaces.domain.workspaces import personal_workspace_name
from apps.workspaces.gateways import (
    invitation_gateway,
    membership_gateway,
    person_gateway,
    signup_gateway,
)
from apps.workspaces.usecases import _invitations, _signups
from core.user_action import user_action

if TYPE_CHECKING:
    from django.contrib.auth.models import User


# UI-only (ADR-001, "Sign up"): a person makes their own credential.
@user_action(ui_only=True)
def execute(
    token: str,
    name: str,
    password: str,
    invitation_id: int | None,
    *,
    device_id: str | None = None,
) -> "User":
    """Create the account the sign-up link of `token` proved the address
    for (K166.1): a person who signs in with that address and `password`
    (the form validated it), named `name`. With `invitation_id` (the
    pending invitation the page offered) they join its workspace with its
    role, published as `invitation.accepted`; without it they get a
    workspace of their own. Returns them, for the view to sign them in.

    All in one transaction. The link works once (compare-and-set on
    used_at): a replay, a second tab or a race gets SignupLinkUnusable and
    makes no second account. Raises SignupClosed; AccountExists (the
    address got an account since); InvitationUnusable (the invitation was
    revoked, accepted or expired meanwhile, or invitations are off). A
    refusal leaves no account and the link usable.

    Records signup_completed (K208) in the same transaction, `public` even
    with an invitation: the door counts, not the team. Its device is the
    one stored when the link was asked for, else `device_id`, the browser
    finishing it (the caller passes it only when it may be sent). An
    external sign-up is announced there too (K326.5, record_signup_event).
    """
    _signups.ensure_open()
    at = now()
    with transaction.atomic():
        pending = signup_gateway.take(token, at)
        if pending is None:
            raise SignupLinkUnusable()
        username = username_for(pending.email, pending.pk)
        user = person_gateway.create_account(username, pending.email, name, password)
        if invitation_id is None:
            workspace_name = personal_workspace_name(display_name(name, "", username))
            workspace_id = membership_gateway.create_personal_workspace(user.pk, workspace_name).pk
        else:
            workspace_id = _join(user.pk, invitation_id, pending.email, at)
        completion = SignupCompletion(
            person_id=user.pk,
            workspace_id=workspace_id,
            method=SignupMethod.PUBLIC,
            workspace_owner=invitation_id is None,
            device_id=pending.device_id or device_id,
        )
        record_signup_completed.execute(completion)
        record_signup_event.execute(completion, at)
        return user


def _join(user_id: int, invitation_id: int, email: str, at: datetime) -> int:
    """The workspace joined."""
    invitation = (
        invitation_gateway.take_for(invitation_id, email, at)
        if invitation_gateway.enabled()
        else None
    )
    if invitation is None:
        raise InvitationUnusable()
    _invitations.join(user_id, invitation)
    return invitation.workspace_id

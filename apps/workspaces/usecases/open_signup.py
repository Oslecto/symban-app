from datetime import datetime

from django.utils.timezone import now

from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import AccountExists, SignupLinkUnusable
from apps.workspaces.domain.people import build_person
from apps.workspaces.domain.signup import SignupInvitation, SignupPage
from apps.workspaces.gateways import invitation_gateway, person_gateway, signup_gateway
from apps.workspaces.usecases import _signups
from core.user_action import user_action


# UI-only (ADR-001, "Sign up"): the page behind the emailed link.
@user_action(ui_only=True)
def execute(token: str) -> SignupPage:
    """What the sign-up link of `token` shows (K166.1): the address it
    proved and, when invitations are on, the newest pending invitation to
    that address, which the page offers to join instead of starting a
    workspace. Reads only.

    Raises SignupClosed; SignupLinkUnusable for a wrong, expired or used
    link alike; AccountExists when the address got an account since the
    link was sent (sign in instead).
    """
    _signups.ensure_open()
    at = now()
    pending = signup_gateway.find_usable(token, at)
    if pending is None:
        raise SignupLinkUnusable()
    if person_gateway.account_exists(pending.email):
        raise AccountExists()
    return SignupPage(email=pending.email, invitation=_invitation_for(pending.email, at))


def _invitation_for(email: str, at: datetime) -> SignupInvitation | None:
    if not invitation_gateway.enabled():
        return None
    invitation = invitation_gateway.newest_pending_for(email, at)
    if invitation is None:
        return None
    inviter = invitation.invited_by
    return SignupInvitation(
        id=invitation.pk,
        workspace_name=invitation.workspace.name,
        invited_by=(
            build_person(
                inviter.pk, inviter.first_name, inviter.last_name, inviter.get_username()
            ).display_name
            if inviter
            else None
        ),
        role=Role(invitation.role),
    )

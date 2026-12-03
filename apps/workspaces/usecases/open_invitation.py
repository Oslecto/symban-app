from django.utils.timezone import now

from apps.workspaces.domain.acceptance import (
    InvitationPage,
    signed_in_screen,
    visitor_screen,
)
from apps.workspaces.domain.entities import Person, Role
from apps.workspaces.domain.exceptions import InvitationUnusable
from apps.workspaces.domain.people import build_person
from apps.workspaces.gateways import invitation_gateway, membership_gateway, person_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Workspace people"): the page behind the emailed link.
@user_action(ui_only=True)
def execute(token: str, person: Person | None) -> InvitationPage:
    """What the accept page shows for `token` (K141.3) to `person` (None:
    nobody signed in). Reads only: a signed-in person without a workspace
    is not given one here.

    Raises InvitationUnusable for a wrong, expired, revoked, used or
    replaced link alike, so the page says the same for all of them.
    """
    invitation = invitation_gateway.find_usable(token, now())
    if invitation is None:
        raise InvitationUnusable()
    current = None
    if person is None:
        screen = visitor_screen(person_gateway.account_exists(invitation.email))
    else:
        current = membership_gateway.current_workspace(person.id)
        screen = signed_in_screen(
            invitation.email,
            invitation.workspace_id,
            person_gateway.email_of(person.id),
            current,
        )
    inviter = invitation.invited_by
    return InvitationPage(
        screen=screen,
        workspace_name=invitation.workspace.name,
        invited_by=(
            build_person(
                inviter.pk, inviter.first_name, inviter.last_name, inviter.get_username()
            ).display_name
            if inviter
            else None
        ),
        email=invitation.email,
        role=Role(invitation.role),
        current_workspace=current.name if current else None,
    )

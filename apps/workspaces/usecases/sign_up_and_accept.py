from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.timezone import now

from apps.analytics.domain.signups import SignupCompletion, SignupMethod
from apps.analytics.usecases import record_signup_completed
from apps.lifecycle.usecases import record_signup_event
from apps.workspaces.domain.acceptance import username_for
from apps.workspaces.domain.exceptions import AccountExists, InvitationUnusable
from apps.workspaces.gateways import invitation_gateway, person_gateway
from apps.workspaces.usecases import _invitations
from core.user_action import user_action

if TYPE_CHECKING:
    from django.contrib.auth.models import User


@user_action(ui_only=True)
def execute(token: str, name: str, password: str, *, device_id: str | None = None) -> "User":
    """Someone without an account accepts the invitation of `token`
    (K141.3): a new person who signs in with the invitation's email and
    `password` (the form validated it), named `name`, member of its
    workspace with its role and no personal workspace. Returns them, for
    the view to sign them in. Published as `invitation.accepted`, with the
    new person as the actor.

    Opening the emailed link proves the address, so the account takes the
    invitation's email and nothing else. Single use, as accept_invitation:
    a replay gets InvitationUnusable and makes no second account.

    UI-only (ADR-001, "Workspace people"). Raises InvitationUnusable or
    AccountExists (the email has an account: sign in and accept); either
    leaves no account behind and the invitation as it was.

    Records signup_completed (K208, `invite`) in the same transaction, with
    `device_id`, the accepting browser's (the caller passes it only when it
    may be sent). An invited owner made no workspace: not its owner there.
    An external sign-up is announced there too (K326.5, record_signup_event).
    """
    at = now()
    with transaction.atomic():
        invitation = invitation_gateway.take(token, at)
        if invitation is None:
            raise InvitationUnusable()
        if person_gateway.account_exists(invitation.email):
            raise AccountExists()
        user = person_gateway.create_account(
            username_for(invitation.email, invitation.pk), invitation.email, name, password
        )
        _invitations.join(user.pk, invitation)
        completion = SignupCompletion(
            person_id=user.pk,
            workspace_id=invitation.workspace_id,
            method=SignupMethod.INVITE,
            workspace_owner=False,
            device_id=device_id,
        )
        record_signup_completed.execute(completion)
        record_signup_event.execute(completion, at)
        return user

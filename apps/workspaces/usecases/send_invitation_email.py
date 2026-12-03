"""The worker's half of an invitation (K141.2): send the email of its
current version, at most once."""

from django.db import transaction
from django.utils.timezone import now

from apps.accounts.domain.exceptions import EmailNotConfigured
from apps.accounts.gateways import email_gateway
from apps.workspaces.domain.invitations import InvitationStatus, idempotency_key, is_expired
from apps.workspaces.domain.people import display_name
from apps.workspaces.gateways import invitation_gateway


def execute(invitation_id: int) -> bool:
    """Send the email of the invitation's current version. True when this
    run sent it. False when there is nothing to send: it was revoked or
    accepted, it expired, or this version's email was already claimed (a
    replay, or two jobs after a quick Resend: the first one sends the
    newest link and the second finds it sent).

    Raises InvitationNotFound; EmailNotConfigured before claiming
    anything; and whatever fails after the claim (EmailNotSent,
    EmailRejected, a template error) after undoing it, so reprocessing the
    job sends the email. If the process dies between the claim and the
    send, nothing undoes the claim: that version of the email is lost and
    a later run of this job does not send it. The owner resolves it with
    Resend, which starts a new version. The link of one version is the
    same on every try, so Resend dedupes a retry whose first answer was lost.
    """
    invitation = invitation_gateway.get(invitation_id)
    if invitation.status != InvitationStatus.PENDING or is_expired(invitation.expires_at, now()):
        return False
    version, previous = invitation.version, invitation.sent_version
    if previous == version:
        return False
    if not email_gateway.is_configured():
        raise EmailNotConfigured()
    # Committed before the relay is called: a run that dies after sending
    # cannot be replayed into a second email.
    with transaction.atomic():
        if not invitation_gateway.claim(invitation.pk, version, previous):
            return False
    try:
        inviter = invitation.invited_by
        email = email_gateway.invitation_email(
            invitation.email,
            invitation_gateway.link_for(invitation),
            inviter=(
                display_name(inviter.first_name, inviter.last_name, inviter.get_username())
                if inviter is not None
                else "Someone"
            ),
            workspace=invitation.workspace.name,
            expires_at=invitation.expires_at,
        )
        email_gateway.send(email, idempotency_key=idempotency_key(invitation.pk, version))
    except Exception:
        invitation_gateway.release(invitation.pk, version, previous)
        raise
    return True

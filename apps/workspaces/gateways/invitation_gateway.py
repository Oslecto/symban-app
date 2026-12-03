"""Invitation rows (K141.2) and the token of their link.

The token is an HMAC, under SECRET_KEY, of a random salt stored per
version: the worker rebuilds the same link on every retry of one version,
and the row alone (a database leak) does not open it. Only its hash is
stored. Rotating SECRET_KEY breaks the links of emails not sent yet;
Resend makes new ones.
"""

import base64
import secrets
from datetime import datetime

from django.conf import settings
from django.db.models import Count, F, Q, QuerySet
from django.urls import reverse
from django.utils.crypto import salted_hmac

from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import InvitationNotFound
from apps.workspaces.domain.invitations import (
    InvitationSendCounts,
    InvitationStatus,
    expires_at,
    hash_token,
)
from apps.workspaces.models import Invitation, InvitationSend

_KEY_SALT = "apps.workspaces.invitation"


def enabled() -> bool:
    """INVITATIONS_ENABLED: off until K143 (see config/settings/base.py)."""
    return bool(settings.INVITATIONS_ENABLED)


def _token(salt: str) -> str:
    digest = salted_hmac(_KEY_SALT, salt, algorithm="sha256").digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _new_secret() -> tuple[str, str]:
    """A fresh (salt, token hash) pair: one version of the link."""
    salt = secrets.token_urlsafe(32)
    return salt, hash_token(_token(salt))


def create(workspace_id: int, email: str, role: Role, invited_by_id: int, now: datetime) -> int:
    """A pending invitation, version 1, expiring INVITATION_LIFETIME from
    `now`. The caller holds the workspace's member locks, so a second
    pending invitation for the email cannot appear meanwhile."""
    salt, token_hash = _new_secret()
    return Invitation.objects.create(
        workspace_id=workspace_id,
        email=email,
        role=role,
        invited_by_id=invited_by_id,
        token_salt=salt,
        token_hash=token_hash,
        expires_at=expires_at(now),
    ).pk


def pending_emails(workspace_id: int, emails: tuple[str, ...]) -> frozenset[str]:
    """Which of `emails` (normalised) have a pending invitation here."""
    return frozenset(
        Invitation.objects.filter(
            workspace_id=workspace_id, email__in=emails, status=InvitationStatus.PENDING
        ).values_list("email", flat=True)
    )


def get_in_workspace(workspace_id: int, invitation_id: int) -> Invitation:
    """The workspace's invitation, row-locked until the transaction ends.
    Raises InvitationNotFound, also for another workspace's invitation."""
    try:
        return Invitation.objects.select_for_update().get(
            pk=invitation_id, workspace_id=workspace_id
        )
    except Invitation.DoesNotExist as exc:
        raise InvitationNotFound() from exc


def rotate(invitation_id: int, now: datetime) -> int:
    """A new version of the link: new token (the old one stops working)
    and a fresh expiry; the role stays. Returns the new version."""
    salt, token_hash = _new_secret()
    Invitation.objects.filter(pk=invitation_id).update(
        token_salt=salt,
        token_hash=token_hash,
        expires_at=expires_at(now),
        version=F("version") + 1,
    )
    return Invitation.objects.values_list("version", flat=True).get(pk=invitation_id)


def revoke(invitation_id: int) -> None:
    Invitation.objects.filter(pk=invitation_id).update(status=InvitationStatus.REVOKED)


def list_pending(workspace_id: int) -> list[Invitation]:
    """The workspace's pending invitations, newest first."""
    return list(
        Invitation.objects.filter(
            workspace_id=workspace_id, status=InvitationStatus.PENDING
        ).order_by("-created_at", "-pk")
    )


def get(invitation_id: int) -> Invitation:
    """With its workspace and inviter, for the email. Raises
    InvitationNotFound (the workspace was deleted)."""
    try:
        return Invitation.objects.select_related("workspace", "invited_by").get(pk=invitation_id)
    except Invitation.DoesNotExist as exc:
        raise InvitationNotFound() from exc


def claim(invitation_id: int, version: int, sent_version: int) -> bool:
    """Compare-and-set `sent_version` -> `version` on a pending invitation
    still at `version`: True for the one run that may send this version's
    email; False when another run did, a Resend made a newer version, or
    it was revoked meanwhile."""
    claimed = Invitation.objects.filter(
        pk=invitation_id,
        status=InvitationStatus.PENDING,
        version=version,
        sent_version=sent_version,
    ).update(sent_version=version)
    return claimed == 1


def release(invitation_id: int, version: int, sent_version: int) -> None:
    """Undo a claim whose email did not go out, so reprocessing the job
    sends it."""
    Invitation.objects.filter(pk=invitation_id, sent_version=version).update(
        sent_version=sent_version
    )


def link_for(invitation: Invitation) -> str:
    """The absolute accept link of the invitation's current version. The
    host is PUBLIC_BASE_URL, never a request's Host (a poisoned Host would
    send the token elsewhere)."""
    path = reverse("workspaces:accept_invitation", kwargs={"token": _token(invitation.token_salt)})
    return f"{settings.PUBLIC_BASE_URL}{path}"


def _usable(token: str, at: datetime) -> "QuerySet[Invitation]":
    """The pending, unexpired invitation whose current link carries
    `token` (at most one: the hash is unique)."""
    return Invitation.objects.filter(
        token_hash=hash_token(token), status=InvitationStatus.PENDING, expires_at__gt=at
    )


def find_usable(token: str, at: datetime) -> Invitation | None:
    """With its workspace and inviter, for the accept page (K141.3); None
    for a wrong, expired, revoked, used or replaced link alike."""
    return _usable(token, at).select_related("workspace", "invited_by").first()


def count_sends(
    workspace_id: int, invited_by_id: int, since_hour: datetime, since_day: datetime
) -> InvitationSendCounts:
    """Emails already asked for in the two windows. `since_day` is the
    older bound: the hour window is a slice of it."""
    tallies = InvitationSend.objects.filter(
        Q(workspace_id=workspace_id) | Q(invited_by_id=invited_by_id),
        created_at__gte=since_day,
    ).aggregate(
        workspace_hour=Count("pk", filter=Q(workspace_id=workspace_id, created_at__gte=since_hour)),
        workspace_day=Count("pk", filter=Q(workspace_id=workspace_id)),
        owner_hour=Count("pk", filter=Q(invited_by_id=invited_by_id, created_at__gte=since_hour)),
        owner_day=Count("pk", filter=Q(invited_by_id=invited_by_id)),
    )
    return InvitationSendCounts(
        owner_hour=tallies["owner_hour"],
        owner_day=tallies["owner_day"],
        workspace_hour=tallies["workspace_hour"],
        workspace_day=tallies["workspace_day"],
    )


def record_send(workspace_id: int, invited_by_id: int) -> None:
    """One invitation email the owner asked to send. Inside the caller's
    transaction, after it decided the quota allows this one."""
    InvitationSend.objects.create(workspace_id=workspace_id, invited_by_id=invited_by_id)


def take(token: str, at: datetime) -> Invitation | None:
    """Compare-and-set the invitation of `token` from pending to accepted
    (K141.3): the one call that may accept it gets it back, with its
    workspace; every other (a replay, a second tab, a race) gets None.
    Inside the caller's transaction, so a refusal raised after it puts the
    invitation back to pending."""
    if _usable(token, at).update(status=InvitationStatus.ACCEPTED) != 1:
        return None
    return Invitation.objects.select_related("workspace").get(token_hash=hash_token(token))


def newest_pending_for(email: str, at: datetime) -> Invitation | None:
    """The newest pending, unexpired invitation to `email` (normalised), in
    any workspace, with its workspace and inviter: what a person signing up
    with that address may join (K166.1)."""
    return (
        Invitation.objects.filter(email=email, status=InvitationStatus.PENDING, expires_at__gt=at)
        .select_related("workspace", "invited_by")
        .order_by("-created_at", "-pk")
        .first()
    )


def take_for(invitation_id: int, email: str, at: datetime) -> Invitation | None:
    """Compare-and-set the pending, unexpired invitation `invitation_id` to
    `email` to accepted (K166.1), as `take` does for a link: the one call
    that may accept it gets it back, with its workspace; None when it was
    revoked, expired, accepted, or is for another address."""
    taken = Invitation.objects.filter(
        pk=invitation_id, email=email, status=InvitationStatus.PENDING, expires_at__gt=at
    ).update(status=InvitationStatus.ACCEPTED)
    if taken != 1:
        return None
    return Invitation.objects.select_related("workspace").get(pk=invitation_id)

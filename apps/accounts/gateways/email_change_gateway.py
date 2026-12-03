"""Pending sign-in email changes (K156.3) and the token of their link.

The token is random and only its hash is stored. `lock_address` takes the
same advisory lock signup uses, so a confirm and a new account cannot both
claim one login email.
"""

from datetime import datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.views.decorators.debug import sensitive_variables

from apps.accounts.domain.email_change import expires_at
from apps.accounts.models import PendingEmailChange
from core.login_email_lock import lock_login_email


def current_email(user_id: int) -> str:
    return str(get_user_model().objects.values_list("email", flat=True).get(pk=user_id))


@sensitive_variables()
def password_matches(user_id: int, password: str) -> bool:
    user = get_user_model().objects.get(pk=user_id)
    return bool(user.check_password(password))


def taken(user_id: int, email: str) -> bool:
    """Whether someone else signs in with `email` (without case)."""
    return bool(get_user_model().objects.filter(email__iexact=email).exclude(pk=user_id).exists())


def pending_email(user_id: int) -> str | None:
    email = (
        PendingEmailChange.objects.filter(user_id=user_id)
        .values_list("new_email", flat=True)
        .first()
    )
    return str(email) if email is not None else None


def lock_user(user_id: int) -> None:
    """The person, row-locked until the transaction ends."""
    get_user_model().objects.select_for_update().get(pk=user_id)


def lock_address(email: str) -> None:
    """Email change's call site for the shared login-email lock (K146)."""
    lock_login_email(email)


def create_pending(user_id: int, new_email: str, token_hash: str, sent_at: datetime) -> int:
    row, _created = PendingEmailChange.objects.update_or_create(
        user_id=user_id,
        defaults={
            "new_email": new_email,
            "token_hash": token_hash,
            "expires_at": expires_at(sent_at),
        },
    )
    return int(row.pk)


def delete_pending(user_id: int) -> str | None:
    """Remove the pending change. The address it named, if there was one."""
    row = PendingEmailChange.objects.filter(user_id=user_id).first()
    if row is None:
        return None
    email = row.new_email
    row.delete()
    return str(email)


def replace_token(
    user_id: int, token_hash: str, sent_at: datetime
) -> tuple[int, str, str, datetime] | None:
    """A new link for the pending change. None when nothing is pending.

    Returns the row id, the address, and the previous hash and expiry so a
    send that fails can put the old link back.
    """
    row = PendingEmailChange.objects.select_for_update().filter(user_id=user_id).first()
    if row is None:
        return None
    previous_hash = row.token_hash
    previous_expiry = row.expires_at
    row.token_hash = token_hash
    row.expires_at = expires_at(sent_at)
    row.save(update_fields=["token_hash", "expires_at"])
    return int(row.pk), row.new_email, previous_hash, previous_expiry


def restore_token(pending_id: int, token_hash: str, expiry: datetime) -> None:
    PendingEmailChange.objects.filter(pk=pending_id).update(
        token_hash=token_hash, expires_at=expiry
    )


def lock_pending(token_hash: str, at: datetime) -> PendingEmailChange | None:
    """The unexpired change whose current link hashes to `token_hash`,
    row-locked. None for a wrong, expired, cancelled or replaced link."""
    return (
        PendingEmailChange.objects.select_for_update()
        .filter(token_hash=token_hash, expires_at__gt=at)
        .first()
    )


def set_login_email(user_id: int, email: str) -> str:
    """Store `email` as the address this person signs in with. Returns the
    address it had, for the notice to that inbox."""
    user = get_user_model().objects.select_for_update().get(pk=user_id)
    previous = str(user.email)
    user.email = email
    user.save(update_fields=["email"])
    return previous


def consume(pending_id: int) -> None:
    PendingEmailChange.objects.filter(pk=pending_id).delete()


@sensitive_variables()
def confirmation_link(token: str) -> str:
    """The absolute confirmation link. The host is PUBLIC_BASE_URL, never a
    request's Host."""
    path = reverse("accounts:email_change_link", kwargs={"token": token})
    return f"{settings.PUBLIC_BASE_URL}{path}"

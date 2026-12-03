"""PasswordResetEmail rows (K117), the accounts a reset may go to, and the
link Django's token generator signs for them."""

from datetime import datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.db.models import Max
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.timezone import now

from apps.accounts.domain.exceptions import PasswordResetEmailNotFound
from apps.accounts.domain.reset import ResetCandidate
from apps.accounts.models import PasswordResetEmail


def candidates_for_update(email: str) -> list[ResetCandidate]:
    """The accounts with this email, without case, locked until the
    transaction ends: two jobs for one account run one after the other, so
    the second sees the first's claim and the rate limit holds. Two are
    enough to tell "exactly one" from "more than one"."""
    users = (
        get_user_model()
        ._default_manager.select_for_update()
        .filter(email__iexact=email)
        .order_by("pk")[:2]
    )
    return [
        ResetCandidate(
            user_id=user.pk,
            is_active=user.is_active,
            has_usable_password=user.has_usable_password(),
        )
        for user in users
    ]


def last_sent_at(user_id: int) -> datetime | None:
    """When the newest email to this account went out (rate limit). Rows
    asked for but never sent do not count."""
    newest: datetime | None = PasswordResetEmail.objects.filter(user_id=user_id).aggregate(
        newest=Max("sent_at")
    )["newest"]
    return newest


def create(email: str) -> int:
    return PasswordResetEmail.objects.create(email=email).pk


def get(reset_email_id: int) -> PasswordResetEmail:
    try:
        return PasswordResetEmail.objects.get(pk=reset_email_id)
    except PasswordResetEmail.DoesNotExist as exc:
        raise PasswordResetEmailNotFound() from exc


def claim(reset_email_id: int, user_id: int) -> bool:
    """Compare-and-set NULL -> now on sent_at, naming the account it goes
    to: True for the one run that may send, False when another run already
    did (or is doing it)."""
    claimed = PasswordResetEmail.objects.filter(pk=reset_email_id, sent_at__isnull=True).update(
        sent_at=now(), user_id=user_id
    )
    return claimed == 1


def release(reset_email_id: int) -> None:
    """Undo a claim whose email did not go out, so reprocessing the job
    sends it."""
    PasswordResetEmail.objects.filter(pk=reset_email_id).update(sent_at=None)


def user(user_id: int) -> User:
    account: User = get_user_model()._default_manager.get(pk=user_id)
    return account


def delete_created_before(cutoff: datetime) -> int:
    deleted, _ = PasswordResetEmail.objects.filter(created_at__lt=cutoff).delete()
    return deleted


def link_for(user: User) -> str:
    """The absolute set-a-new-password link: the host is PUBLIC_BASE_URL,
    never a request's Host (a poisoned Host would send the token to an
    attacker's site). The token works once (it changes with the password
    and the last sign-in) and for PASSWORD_RESET_TIMEOUT seconds."""
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    path = reverse("accounts:password_reset_confirm", kwargs={"uidb64": uidb64, "token": token})
    return f"{settings.PUBLIC_BASE_URL}{path}"

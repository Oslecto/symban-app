"""Builders shared by the password reset tests (K117)."""

from datetime import timedelta

from django.contrib.auth.models import User
from django.utils.timezone import now

from apps.accounts.models import PasswordResetEmail
from apps.workspaces.factories import UserFactory

OLD_PASSWORD = "Old-pass-for-tests-1"  # pragma: allowlist secret


def a_user(
    email: str = "ana@example.com", *, is_active: bool = True, usable_password: bool = True
) -> User:
    """A person who signs in with `email` and OLD_PASSWORD (or, without a
    usable password, some other way)."""
    user = UserFactory.create(email=email, is_active=is_active)
    if usable_password:
        user.set_password(OLD_PASSWORD)
    else:
        user.set_unusable_password()
    user.save()
    return user


def a_request(email: str = "ana@example.com") -> PasswordResetEmail:
    """A reset asked for `email`, as the request page writes it."""
    return PasswordResetEmail.objects.create(email=email)


def sent_to(user: User, ago: timedelta) -> PasswordResetEmail:
    """An email already sent to `user` `ago` (rate limit), without mocking the clock."""
    return PasswordResetEmail.objects.create(email=user.email, user=user, sent_at=now() - ago)


def age(reset_email_id: int, by: timedelta) -> None:
    """Move a request into the past, instead of mocking the clock."""
    row = PasswordResetEmail.objects.get(pk=reset_email_id)
    PasswordResetEmail.objects.filter(pk=reset_email_id).update(created_at=row.created_at - by)

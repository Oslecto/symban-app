from collections.abc import Collection

from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction

from apps.workspaces.domain.exceptions import AccountExists
from core.login_email_lock import lock_login_email


def upsert_person(username: str, email: str, password: str) -> User:
    """The user with this username, created if missing, with exactly this
    email and password. Mirrors a final state, so running it again leaves
    the same single user and a password that still works."""
    user, _ = get_user_model().objects.get_or_create(username=username)
    user.email = email
    user.set_password(password)
    user.save(update_fields=["email", "password"])
    return user


def find_person(user_id: int) -> User | None:
    return get_user_model().objects.filter(pk=user_id).first()


def email_of(user_id: int) -> str:
    return get_user_model().objects.values_list("email", flat=True).get(pk=user_id)


def lock(user_id: int) -> User:
    """The person, row-locked until the transaction ends: one person's
    accepts run one after the other (K141.3)."""
    return get_user_model().objects.select_for_update().get(pk=user_id)


def account_exists(email: str) -> bool:
    """Whether a person signs in with `email` (matched without case, as
    the login page does)."""
    return get_user_model().objects.filter(email__iexact=email).exists()


def _lock_account_email(email: str) -> None:
    """One creator of this email at a time, until the transaction commits.

    Username uniqueness does that when the username is the email. A longer
    email is stored under a different username per invitation
    (`username_for`), so both accepts used to pass the check and both
    insert (K146). The lock is held for the caller's transaction: releasing the
    savepoint around the insert keeps it. hashtext can collide, and a
    collision only makes an unrelated email wait its turn.
    """
    lock_login_email(email)


def create_account(username: str, email: str, name: str, password: str) -> User:
    """A new person who signs in with `email` and `password`; `name` is
    their full name (one field on the accept page). Raises AccountExists
    when that email already has an account, or the username is taken."""
    try:
        with transaction.atomic():
            _lock_account_email(email)
            if account_exists(email):
                raise AccountExists()
            return get_user_model().objects.create_user(
                username=username, email=email, password=password, first_name=name
            )
    except IntegrityError as exc:
        raise AccountExists() from exc


def list_people(user_ids: Collection[int]) -> list[User]:
    """Those people, by id, the ones that still exist. One query (K400)."""
    return list(get_user_model().objects.filter(pk__in=user_ids).order_by("pk"))

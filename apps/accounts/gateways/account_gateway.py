from django.contrib.auth import get_user_model
from django.contrib.auth.models import User
from django.views.decorators.debug import sensitive_variables


def get_user(user_id: int) -> User:
    return get_user_model().objects.get(pk=user_id)


# __ALL__: Django's hasher frames name the secret `password` and
# `raw_password`. A list that names only this argument would leave those
# copies visible. The decorator masks only while DEBUG is off; the password
# view's reporter filter keeps the mask on for that page.
@sensitive_variables()
def password_matches(user: User, raw_password: str) -> bool:
    """Whether `raw_password` is this person's current password.

    The same check a sign-in uses (`User.check_password`). Login keeps no
    attempt counter, so neither does this: one guess is one hash.
    """
    return user.check_password(raw_password)


@sensitive_variables()
def set_password(user: User, raw_password: str) -> User:
    user.set_password(raw_password)
    user.save(update_fields=["password"])
    return user


def rename(user_id: int, name: str) -> User:
    """Store `name` as this person's whole name.

    Signup keeps the name in first_name and leaves last_name empty
    (person_gateway.create_account). Clearing last_name here stops an older
    last name from staying on the avatar after the person edits the one
    field.
    """
    user = get_user_model().objects.get(pk=user_id)
    user.first_name = name
    user.last_name = ""
    user.save(update_fields=["first_name", "last_name"])
    return user

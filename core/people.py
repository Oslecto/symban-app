from django.contrib.auth.models import AnonymousUser, User

from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.people import build_person


def person_from_user(user: User | AnonymousUser) -> Person | None:
    """The signed-in Django user as a Person, or None when anonymous.

    The one place the HTTP adapters turn `request.user` into the actor that
    use cases receive.
    """
    if not user.is_authenticated:
        return None
    return build_person(user.pk, user.first_name, user.last_name, user.get_username())

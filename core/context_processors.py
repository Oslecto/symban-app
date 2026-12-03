from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from apps.accounts.usecases import account_photo
from apps.tasks.usecases import can_read_reports
from apps.workspaces.domain.entities import Person
from core.people import person_from_user


def current_person(request: HttpRequest) -> dict[str, object]:
    """Expose the signed-in Person to every template (header avatar), their
    photo (K219.3), read only by a page that shows it, and whether they
    read Reports (K400.2), read only by the avatar menu."""
    person = person_from_user(request.user)
    return {
        "person": person,
        "person_photo": _photo(person),
        "can_read_reports": _reports(person),
    }


def _reports(person: Person | None) -> object:
    if person is None:
        return False
    return SimpleLazyObject(lambda: can_read_reports.execute(person.id))


def _photo(person: Person | None) -> object:
    if person is None:
        return None
    return SimpleLazyObject(lambda: account_photo.execute(person.id))

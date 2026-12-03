import pytest

from apps.accounts._email_change_helpers import PASSWORD, a_person
from apps.accounts.usecases import pending_email_change, request_email_change


@pytest.mark.integration
@pytest.mark.django_db
class TestPendingEmailChange:
    def test_none_until_a_change_is_waiting(self) -> None:
        person = a_person()

        assert pending_email_change.execute(person.pk) is None

        request_email_change.execute(person.pk, "bia@example.com", PASSWORD)

        assert pending_email_change.execute(person.pk) == "bia@example.com"

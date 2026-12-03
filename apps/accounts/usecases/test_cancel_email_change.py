import pytest
from django.core import mail

from apps.accounts._email_change_helpers import PASSWORD, a_person, token_in
from apps.accounts.domain.exceptions import ConfirmLinkUnusable
from apps.accounts.models import PendingEmailChange
from apps.accounts.usecases import cancel_email_change, confirm_email_change, request_email_change

NEW = "bia@example.com"


@pytest.mark.integration
@pytest.mark.django_db
class TestCancelEmailChange:
    def test_deletes_the_pending_change_so_its_link_stops_working(self) -> None:
        person = a_person()
        request_email_change.execute(person.pk, NEW, PASSWORD)
        token = token_in(mail.outbox[0])

        assert cancel_email_change.execute(person.pk) == NEW
        assert cancel_email_change.execute(person.pk) is None
        assert PendingEmailChange.objects.count() == 0
        with pytest.raises(ConfirmLinkUnusable):
            confirm_email_change.execute(token)

        person.refresh_from_db()
        assert person.email == "ana@example.com"

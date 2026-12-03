from datetime import timedelta

import pytest

from apps.accounts._reset_helpers import a_request, age
from apps.accounts.domain.reset import KEEP_FOR
from apps.accounts.models import PasswordResetEmail
from apps.accounts.usecases import purge_password_reset_emails


@pytest.mark.integration
@pytest.mark.django_db
class TestPurgePasswordResetEmails:
    def test_deletes_the_rows_older_than_a_day_only(self) -> None:
        old, recent = a_request(), a_request()
        age(old.pk, by=KEEP_FOR + timedelta(seconds=1))
        age(recent.pk, by=KEEP_FOR - timedelta(minutes=1))

        assert purge_password_reset_emails.execute() == 1

        assert list(PasswordResetEmail.objects.values_list("pk", flat=True)) == [recent.pk]

    def test_idempotent_a_second_run_deletes_nothing(self) -> None:
        age(a_request().pk, by=KEEP_FOR + timedelta(seconds=1))

        assert [purge_password_reset_emails.execute() for _ in range(2)] == [1, 0]

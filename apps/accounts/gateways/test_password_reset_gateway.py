from datetime import timedelta

import pytest
from django.db import transaction
from django.utils.timezone import now

from apps.accounts._reset_helpers import a_request, a_user, age, sent_to
from apps.accounts.domain.reset import ResetCandidate
from apps.accounts.gateways import password_reset_gateway
from apps.accounts.models import PasswordResetEmail


@pytest.mark.integration
@pytest.mark.django_db
class TestCandidatesForUpdate:
    def test_reads_each_account_state(self) -> None:
        ana = a_user("ana@example.com", is_active=False, usable_password=False)

        with transaction.atomic():
            candidates = password_reset_gateway.candidates_for_update("ANA@example.com")

        assert candidates == [
            ResetCandidate(user_id=ana.pk, is_active=False, has_usable_password=False)
        ]

    def test_two_are_enough_to_tell_a_shared_email(self) -> None:
        users = [a_user("ana@example.com") for _ in range(3)]

        with transaction.atomic():
            candidates = password_reset_gateway.candidates_for_update("ana@example.com")

        assert [c.user_id for c in candidates] == [users[0].pk, users[1].pk]


@pytest.mark.integration
@pytest.mark.django_db
class TestClaim:
    def test_only_the_first_claim_wins_and_names_the_account(self) -> None:
        ana = a_user()
        row = a_request()

        assert [password_reset_gateway.claim(row.pk, ana.pk) for _ in range(2)] == [True, False]
        row.refresh_from_db()
        assert row.user_id == ana.pk

    def test_release_lets_the_row_be_claimed_again(self) -> None:
        ana = a_user()
        row = a_request()
        password_reset_gateway.claim(row.pk, ana.pk)

        password_reset_gateway.release(row.pk)

        assert password_reset_gateway.claim(row.pk, ana.pk) is True


@pytest.mark.integration
@pytest.mark.django_db
def test_last_sent_at_is_the_newest_email_sent_to_the_account() -> None:
    ana, bob = a_user(), a_user("bob@example.com")
    assert password_reset_gateway.last_sent_at(ana.pk) is None
    sent_to(ana, ago=timedelta(hours=1))
    newest = sent_to(ana, ago=timedelta(minutes=2))
    sent_to(bob, ago=timedelta(seconds=1))
    a_request()  # asked for, never sent: not counted

    assert password_reset_gateway.last_sent_at(ana.pk) == newest.sent_at


@pytest.mark.integration
@pytest.mark.django_db
def test_delete_created_before_counts_what_it_deleted() -> None:
    old, recent = a_request(), a_request()
    age(old.pk, by=timedelta(days=2))

    assert password_reset_gateway.delete_created_before(now() - timedelta(days=1)) == 1
    assert list(PasswordResetEmail.objects.values_list("pk", flat=True)) == [recent.pk]

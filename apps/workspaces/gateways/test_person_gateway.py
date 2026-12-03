import pytest
from django.contrib.auth.models import User

from apps.workspaces.domain.exceptions import AccountExists
from apps.workspaces.factories import UserFactory
from apps.workspaces.gateways import person_gateway


@pytest.mark.integration
@pytest.mark.django_db
class TestUpsertPerson:
    def test_creates_the_user_with_email_and_password(self) -> None:
        user = person_gateway.upsert_person("ana", "ana@example.com", "pw-one")

        stored = User.objects.get(pk=user.pk)
        assert (stored.username, stored.email) == ("ana", "ana@example.com")
        assert stored.check_password("pw-one")

    def test_idempotent_upsert_updates_the_existing_user(self) -> None:
        existing = UserFactory.create(username="ana", email="old@example.com")

        person_gateway.upsert_person("ana", "ana@example.com", "pw-two")
        person_gateway.upsert_person("ana", "ana@example.com", "pw-two")

        [stored] = User.objects.filter(username="ana")
        assert (stored.pk, stored.email) == (existing.pk, "ana@example.com")
        assert stored.check_password("pw-two")


@pytest.mark.integration
@pytest.mark.django_db
class TestFindPerson:
    def test_finds_the_user_by_id(self) -> None:
        user = person_gateway.upsert_person("ana", "ana@example.com", "pw-1")

        assert person_gateway.find_person(user.pk) == user

    def test_is_none_for_an_unknown_id(self) -> None:
        assert person_gateway.find_person(999_999) is None


@pytest.mark.integration
@pytest.mark.django_db
class TestAccounts:
    """What accepting an invitation needs of people (K141.3)."""

    def test_an_account_exists_by_email_without_case(self) -> None:
        UserFactory.create(email="Ana@Example.com")

        assert person_gateway.account_exists("ana@example.com") is True
        assert person_gateway.account_exists("bia@example.com") is False

    def test_creates_an_account_that_signs_in_by_email(self) -> None:
        user = person_gateway.create_account(
            "ana@example.com", "ana@example.com", "Ana Lima", "a-long-passphrase-9"
        )

        stored = User.objects.get(pk=user.pk)
        assert (stored.username, stored.email, stored.first_name, stored.last_name) == (
            "ana@example.com",
            "ana@example.com",
            "Ana Lima",
            "",
        )
        assert stored.check_password("a-long-passphrase-9") is True

    def test_a_taken_username_is_an_existing_account(self) -> None:
        UserFactory.create(username="ana@example.com")

        with pytest.raises(AccountExists):
            person_gateway.create_account("ana@example.com", "ana@example.com", "Ana", "x")

        assert User.objects.filter(username="ana@example.com").count() == 1

    def test_email_of_and_lock_read_the_person(self) -> None:
        user = UserFactory.create(email="ana@example.com")

        assert person_gateway.email_of(user.pk) == "ana@example.com"
        assert person_gateway.lock(user.pk) == user


@pytest.mark.integration
@pytest.mark.django_db
class TestListPeople:
    def test_the_people_that_exist_by_id(self) -> None:
        ana, bia = UserFactory.create(), UserFactory.create()
        UserFactory.create()

        people = person_gateway.list_people({bia.pk, ana.pk, 999_999})

        assert [p.pk for p in people] == sorted([ana.pk, bia.pk])

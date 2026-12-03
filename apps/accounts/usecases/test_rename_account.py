import pytest
from django.contrib.auth.models import User

from apps.accounts.domain.exceptions import InvalidPersonName
from apps.accounts.domain.names import PERSON_NAME_MAX_LENGTH
from apps.accounts.usecases import rename_account
from apps.workspaces.factories import UserFactory


@pytest.mark.unit
def test_name_limit_matches_the_stored_field() -> None:
    assert User._meta.get_field("first_name").max_length == PERSON_NAME_MAX_LENGTH


def _person() -> User:
    person = UserFactory.create(email="ana@example.com", first_name="Ana", last_name="Lima")
    person.set_password("secret")
    person.save()
    return person


@pytest.mark.integration
@pytest.mark.django_db
class TestRenameAccount:
    def test_saves_the_normalized_name_and_leaves_sign_in_alone(self) -> None:
        person = _person()
        password = person.password

        renamed = rename_account.execute(person.pk, "  Ada   Lovelace ")

        person.refresh_from_db()
        assert renamed.pk == person.pk
        assert (person.first_name, person.last_name, person.email, person.password) == (
            "Ada Lovelace",
            "",
            "ana@example.com",
            password,
        )

    def test_saving_again_lands_on_the_same_name(self) -> None:
        person = _person()

        rename_account.execute(person.pk, "Ada Lovelace")
        rename_account.execute(person.pk, "Ada Lovelace")

        person.refresh_from_db()
        assert User.objects.count() == 1
        assert (person.first_name, person.last_name) == ("Ada Lovelace", "")

    def test_refuses_a_blank_name_and_keeps_the_old_one(self) -> None:
        person = _person()

        with pytest.raises(InvalidPersonName, match=r"^Enter your name\.$"):
            rename_account.execute(person.pk, "   ")

        person.refresh_from_db()
        assert (person.first_name, person.last_name) == ("Ana", "Lima")

    def test_refuses_a_name_over_the_field_and_keeps_the_old_one(self) -> None:
        person = _person()

        with pytest.raises(InvalidPersonName, match="150"):
            rename_account.execute(person.pk, "n" * 151)

        person.refresh_from_db()
        assert person.first_name == "Ana"

    def test_renaming_one_person_leaves_the_other(self) -> None:
        ana = _person()
        bia = UserFactory.create(email="bia@example.com", first_name="Bia", last_name="Costa")

        rename_account.execute(ana.pk, "Ada")

        bia.refresh_from_db()
        assert (bia.first_name, bia.last_name, bia.email) == ("Bia", "Costa", "bia@example.com")

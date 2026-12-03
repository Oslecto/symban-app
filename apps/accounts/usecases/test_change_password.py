import pytest
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.cache import caches
from django.core.exceptions import ValidationError
from redis.exceptions import RedisError

from apps.accounts.domain.exceptions import PasswordChangeRefused
from apps.accounts.domain.passwords import NULL_CHARACTERS
from apps.accounts.gateways import account_gateway
from apps.accounts.usecases import change_password
from apps.workspaces.factories import UserFactory

CURRENT = "current"
NEW = "new"
CONFIRM = "confirm"
INCORRECT = "Your current password is incorrect."
MISMATCH = "The two passwords don't match."
TOO_MANY = "Too many attempts. Try again later."
OLD = "secret"
CHOSEN = "river-lantern-42"


def _person(**kwargs: str) -> User:
    person = UserFactory.create(
        email=kwargs.get("email", "ana@example.com"),
        first_name=kwargs.get("first_name", "Ana"),
        last_name=kwargs.get("last_name", "Lima"),
        username=kwargs.get("username", "ana"),
    )
    person.set_password(OLD)
    person.save()
    return person


def _messages(exc: PasswordChangeRefused, field: str) -> list[str]:
    return [error.message for error in exc.errors if error.field == field]


def _change(person: User, current: str = OLD, new: str = CHOSEN, confirm: str = CHOSEN) -> User:
    return change_password.execute(person.pk, current, new, confirm)


@pytest.mark.integration
@pytest.mark.django_db
class TestChangePassword:
    def test_sets_the_password_and_leaves_the_rest_of_the_account(self) -> None:
        person = _person()
        email, first, last = person.email, person.first_name, person.last_name

        changed = _change(
            person, new="correct horse battery staple", confirm="correct horse battery staple"
        )

        person.refresh_from_db()
        assert changed.pk == person.pk
        assert person.check_password("correct horse battery staple")
        assert not person.check_password(OLD)
        assert (person.email, person.first_name, person.last_name) == (email, first, last)

    def test_setting_it_again_uses_the_new_current_password(self) -> None:
        person = _person()
        _change(person)

        _change(person, current=CHOSEN, new="symban-lantern-99", confirm="symban-lantern-99")

        person.refresh_from_db()
        assert person.check_password("symban-lantern-99")
        assert User.objects.count() == 1

    def test_five_wrong_passwords_then_stop_the_checks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        person = _person()
        stored = person.password
        calls = 0
        real = account_gateway.password_matches

        def counted(user: User, raw_password: str) -> bool:
            nonlocal calls
            calls += 1
            return real(user, raw_password)

        monkeypatch.setattr(account_gateway, "password_matches", counted)
        for _ in range(5):
            with pytest.raises(PasswordChangeRefused) as caught:
                _change(person, current="not-the-password")
            assert _messages(caught.value, CURRENT) == [INCORRECT]

        with pytest.raises(PasswordChangeRefused) as blocked:
            _change(person, current=OLD, new="abc", confirm="abd")

        person.refresh_from_db()
        assert _messages(blocked.value, CURRENT) == [TOO_MANY]
        assert MISMATCH in _messages(blocked.value, CONFIRM)
        assert calls == 5
        assert person.password == stored

    def test_a_correct_current_password_clears_the_failed_attempts(self) -> None:
        person = _person()
        for _ in range(4):
            with pytest.raises(PasswordChangeRefused):
                _change(person, current="not-the-password")

        with pytest.raises(PasswordChangeRefused):
            _change(person, new="abc", confirm="abc")

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, current="not-the-password")

        assert _messages(caught.value, CURRENT) == [INCORRECT]

    def test_a_dead_attempt_counter_refuses_without_checking_the_password(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        person = _person()
        stored = person.password

        def unavailable(key: str, default: object = None) -> object:
            raise RedisError("down")

        def hashed(user: User, raw_password: str) -> bool:
            raise AssertionError(raw_password)

        monkeypatch.setattr(caches["ratelimit"], "get", unavailable)
        monkeypatch.setattr(account_gateway, "password_matches", hashed)

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person)

        person.refresh_from_db()
        assert _messages(caught.value, CURRENT) == [TOO_MANY]
        assert person.password == stored

    def test_a_nul_does_not_spend_an_attempt(self) -> None:
        person = _person()
        for _ in range(5):
            with pytest.raises(PasswordChangeRefused) as caught:
                _change(person, current="river\x00lantern")
            assert _messages(caught.value, CURRENT) == [NULL_CHARACTERS]

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, current="not-the-password")

        assert _messages(caught.value, CURRENT) == [INCORRECT]

    def test_a_wrong_current_password_changes_nothing(self) -> None:
        person = _person()
        stored = person.password

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, current="not-the-password")

        person.refresh_from_db()
        assert _messages(caught.value, CURRENT) == [INCORRECT]
        assert _messages(caught.value, NEW) == []
        assert person.password == stored

    def test_a_policy_failure_shows_the_validator_message_and_changes_nothing(self) -> None:
        person = _person(first_name="Rita Moraes", last_name="")
        stored = person.password
        with pytest.raises(ValidationError) as expected:
            validate_password("Rita Moraes", person)

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, new="Rita Moraes", confirm="Rita Moraes")

        person.refresh_from_db()
        assert _messages(caught.value, NEW) == expected.value.messages
        assert _messages(caught.value, CURRENT) == []
        assert person.password == stored

    def test_several_validator_messages_are_kept_verbatim(self) -> None:
        person = _person()
        with pytest.raises(ValidationError) as expected:
            validate_password("12345678", person)

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, new="12345678", confirm="12345678")

        assert _messages(caught.value, NEW) == expected.value.messages
        assert len(expected.value.messages) >= 2

    def test_a_mismatch_is_refused_on_the_confirmation(self) -> None:
        person = _person()
        stored = person.password

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, confirm="river-lantern-43")

        person.refresh_from_db()
        assert _messages(caught.value, CONFIRM) == [MISMATCH]
        assert _messages(caught.value, NEW) == []
        assert person.password == stored

    def test_a_policy_failure_and_a_mismatch_are_both_reported(self) -> None:
        person = _person()
        with pytest.raises(ValidationError) as expected:
            validate_password("abc", person)

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, new="abc", confirm="abd")

        assert _messages(caught.value, NEW) == expected.value.messages
        assert _messages(caught.value, CONFIRM) == [MISMATCH]

    def test_a_wrong_current_password_still_reports_the_new_password(self) -> None:
        person = _person()

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, current="not-the-password", confirm="river-lantern-43")

        assert _messages(caught.value, CURRENT) == [INCORRECT]
        assert _messages(caught.value, CONFIRM) == [MISMATCH]

    def test_changing_one_person_leaves_the_other(self) -> None:
        ana = _person()
        bia = _person(email="bia@example.com", first_name="Bia", last_name="Costa", username="bia")
        bia_password = bia.password

        _change(ana)

        bia.refresh_from_db()
        ana.refresh_from_db()
        assert ana.check_password(CHOSEN)
        assert bia.password == bia_password
        assert bia.check_password(OLD)

    def test_a_nul_in_the_current_password_is_not_hashed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        person = _person()

        def hashed(user: User, raw_password: str) -> bool:
            raise AssertionError(raw_password)

        monkeypatch.setattr(account_gateway, "password_matches", hashed)

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, current="river\x00lantern")

        assert _messages(caught.value, CURRENT) == [NULL_CHARACTERS]
        assert "river" not in caught.value.errors[0].message

    def test_a_nul_in_the_new_password_is_refused_before_it_is_saved(self) -> None:
        person = _person()
        stored = person.password

        with pytest.raises(PasswordChangeRefused) as caught:
            _change(person, new="river\x00lantern", confirm="river\x00lantern")

        person.refresh_from_db()
        assert _messages(caught.value, NEW) == [NULL_CHARACTERS]
        assert person.password == stored

    @pytest.mark.parametrize(
        "value",
        [
            "river\tlantern-42",
            "river\u200dlantern-42",
            "river\u200clantern-42",
            "river\u00adlantern-42",
            "k" * 5000,
        ],
    )
    def test_a_password_signup_accepts_can_replace_one_and_be_set(self, value: str) -> None:
        # The current password is one signup would have stored. The new one
        # is judged by validate_password, which accepts it, not by a rule of
        # our own.
        person = _person()
        person.set_password(value)
        person.save()

        changed = _change(person, current=value, new=CHOSEN, confirm=CHOSEN)

        person.refresh_from_db()
        assert changed.pk == person.pk
        assert person.check_password(CHOSEN)
        assert not person.check_password(value)

        _change(person, current=CHOSEN, new=value, confirm=value)

        person.refresh_from_db()
        assert person.check_password(value)

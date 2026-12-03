import logging
import re
import sys
from html import unescape
from typing import TYPE_CHECKING

import pytest
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.signals import got_request_exception
from django.db import DatabaseError
from django.db.backends.utils import CursorWrapper
from django.forms import CharField
from django.http import HttpRequest
from django.test import Client, override_settings
from django.views.debug import ExceptionReporter

from apps.accounts.domain.passwords import NULL_CHARACTERS
from apps.accounts.gateways import account_gateway
from apps.accounts.views import PASSWORD_UPDATED
from apps.workspaces.factories import UserFactory

if TYPE_CHECKING:
    from django.db.backends.utils import _ExecuteParameters
    from django.test.client import _MonkeyPatchedWSGIResponse

HTMX = {"HX-Request": "true"}
ACCOUNT = "/settings/account/"
PASSWORD = "/settings/account/password/"
OLD = "secret"
CHOSEN = "river-lantern-42"
INCORRECT = "Your current password is incorrect."
MISMATCH = "The two passwords don't match."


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


def _data(current: str = OLD, new: str = CHOSEN, confirm: str = CHOSEN) -> dict[str, str]:
    return {"old_password": current, "new_password1": new, "new_password2": confirm}


def _page(response: "_MonkeyPatchedWSGIResponse") -> str:
    # Django escapes apostrophes in HTML. The person reads the sentence.
    return unescape(response.content.decode())


def _messages_for(password: str, person: User) -> list[str]:
    with pytest.raises(ValidationError) as caught:
        validate_password(password, person)
    return list(caught.value.messages)


@pytest.mark.integration
@pytest.mark.django_db
class TestPasswordPage:
    def test_the_password_form_and_the_email_form_both_post(self, client: Client) -> None:
        client.force_login(_person())

        html = _page(client.get(ACCOUNT))

        assert 'id="account-password"' in html
        assert 'action="/settings/account/password/"' in html
        assert 'name="old_password"' in html
        assert 'name="new_password1"' in html
        assert 'name="new_password2"' in html
        assert html.count('type="password"') == 4  # three here, one on the email section
        assert 'autocomplete="current-password"' in html
        assert 'autocomplete="new-password"' in html
        assert "Use the same password rules as when you create or reset a password." in html
        assert ">Update password</button>" in html
        assert "show password" not in html.lower()
        assert 'action="/settings/account/email/"' in html
        assert ">Update email</button>" in html
        assert 'name="current_password"' in html
        assert 'name="new_email"' in html
        assert 'id="account-email-password"' in html

    def test_anonymous_post_is_sent_to_login(self, client: Client) -> None:
        response = client.post(PASSWORD, _data())

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

    def test_get_is_refused(self, client: Client) -> None:
        client.force_login(_person())

        assert client.get(PASSWORD).status_code == 405

    def test_five_wrong_passwords_then_the_page_stops_the_checks(self, client: Client) -> None:
        person = _person()
        client.force_login(person)
        stored = person.password

        for _ in range(5):
            wrong = client.post(PASSWORD, _data(current="not-the-password"), headers=HTMX)
            assert INCORRECT in _page(wrong)

        blocked = client.post(PASSWORD, _data(), headers=HTMX)

        person.refresh_from_db()
        assert "Too many attempts. Try again later." in _page(blocked)
        assert person.password == stored


@pytest.mark.integration
@pytest.mark.django_db
class TestChangePasswordView:
    def test_saves_the_password_keeps_this_session_and_signs_out_the_other(
        self, client: Client
    ) -> None:
        person = _person()
        other = Client()
        other.force_login(person)
        client.force_login(person)

        response = client.post(PASSWORD, _data(), headers=HTMX)

        person.refresh_from_db()
        html = _page(response)
        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        assert person.check_password(CHOSEN)
        assert not person.check_password(OLD)
        assert (person.email, person.first_name, person.last_name) == (
            "ana@example.com",
            "Ana",
            "Lima",
        )
        assert PASSWORD_UPDATED in html
        assert 'role="status"' in html
        assert "data-toast" in html
        assert CHOSEN not in html
        assert f'value="{CHOSEN}"' not in html
        assert client.get(ACCOUNT).status_code == 200
        signed_out = other.get(ACCOUNT)
        assert signed_out.status_code == 302
        assert signed_out["Location"].startswith("/login/")
        client.logout()
        assert client.login(email="ana@example.com", password=CHOSEN)
        assert not Client().login(email="ana@example.com", password=OLD)

    def test_without_javascript_the_page_says_the_password_was_updated(
        self, client: Client
    ) -> None:
        person = _person()
        client.force_login(person)

        response = client.post(PASSWORD, _data(), follow=True)

        person.refresh_from_db()
        assert person.check_password(CHOSEN)
        assert response.redirect_chain == [(ACCOUNT, 302)]
        assert PASSWORD_UPDATED in _page(response)
        assert client.get(ACCOUNT).status_code == 200

    def test_a_posted_user_id_does_not_change_anyone_else(self, client: Client) -> None:
        ana = _person()
        bia = _person(email="bia@example.com", first_name="Bia", last_name="Costa", username="bia")
        bia_password = bia.password
        client.force_login(ana)

        client.post(PASSWORD, {**_data(), "user_id": str(bia.pk)}, headers=HTMX)

        ana.refresh_from_db()
        bia.refresh_from_db()
        assert ana.check_password(CHOSEN)
        assert bia.password == bia_password
        assert bia.check_password(OLD)

    def test_a_wrong_current_password_is_inline_and_not_echoed(self, client: Client) -> None:
        person = _person()
        stored = person.password
        client.force_login(person)
        wrong = "not-the-password"

        response = client.post(
            PASSWORD, _data(current=wrong, confirm="river-lantern-43"), headers=HTMX
        )

        person.refresh_from_db()
        html = _page(response)
        assert response.status_code == 422
        assert INCORRECT in html
        assert MISMATCH in html
        assert 'id="account-current-password-error"' in html
        assert 'aria-invalid="true"' in html
        assert 'aria-describedby="account-current-password-error"' in html
        assert 'role="alert"' in html
        assert wrong not in html
        assert CHOSEN not in html
        assert PASSWORD_UPDATED not in html
        assert "<h1" not in html
        assert person.password == stored

    def test_a_policy_failure_shows_the_validator_text(self, client: Client) -> None:
        person = _person(first_name="Rita Moraes", last_name="")
        stored = person.password
        client.force_login(person)
        expected = _messages_for("Rita Moraes", person)

        response = client.post(
            PASSWORD, _data(new="Rita Moraes", confirm="Rita Moraes"), headers=HTMX
        )

        person.refresh_from_db()
        html = _page(response)
        assert response.status_code == 422
        assert all(message in html for message in expected)
        assert 'id="account-new-password-error"' in html
        assert "account-new-password-help" in html
        assert "Rita Moraes" not in html
        assert person.password == stored

    def test_a_mismatch_is_on_the_confirmation(self, client: Client) -> None:
        person = _person()
        client.force_login(person)

        html = _page(client.post(PASSWORD, _data(confirm="river-lantern-43"), headers=HTMX))

        assert MISMATCH in html
        assert 'id="account-confirm-password-error"' in html
        assert 'aria-describedby="account-confirm-password-error"' in html
        person.refresh_from_db()
        assert person.check_password(OLD)

    def test_a_policy_failure_and_a_mismatch_are_both_shown(self, client: Client) -> None:
        person = _person()
        client.force_login(person)
        expected = _messages_for("abc", person)

        response = client.post(PASSWORD, _data(new="abc", confirm="abd"))

        html = _page(response)
        assert response.status_code == 422
        assert all(message in html for message in expected)
        assert MISMATCH in html
        assert "<h1" in html
        # As a word: a CSRF token on the page can hold "abc" by chance (K170).
        assert re.search(r"\babc\b", html) is None

    def test_empty_fields_name_what_is_missing(self, client: Client) -> None:
        person = _person()
        stored = person.password
        client.force_login(person)

        html = _page(
            client.post(
                PASSWORD,
                {"old_password": "", "new_password1": "", "new_password2": ""},
                headers=HTMX,
            )
        )

        person.refresh_from_db()
        assert "Enter your current password." in html
        assert "Enter a new password." in html
        assert "Confirm the new password." in html
        assert person.password == stored

    def test_post_without_the_csrf_token_is_refused(self) -> None:
        person = _person()
        client = Client(enforce_csrf_checks=True)
        client.force_login(person)

        response = client.post(PASSWORD, _data())

        person.refresh_from_db()
        assert response.status_code == 403
        assert person.check_password(OLD)


# A password an invalid post must never echo, on the page or in an error report.
SECRET = "pw-" + "k" * 32  # pragma: allowlist secret (a test fixture)


@pytest.mark.integration
@pytest.mark.django_db
class TestPasswordInvalidInput:
    @staticmethod
    def _post(person: User, data: dict[str, str], hx: bool) -> "_MonkeyPatchedWSGIResponse":
        client = Client(raise_request_exception=False)
        client.force_login(person)
        headers = HTMX if hx else {}
        return client.post(PASSWORD, data, headers=headers)

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    @pytest.mark.parametrize(
        ("field", "value"),
        [("old_password", SECRET + "\x00")],
    )
    def test_a_nul_is_a_validation_error_and_is_not_echoed(
        self,
        field: str,
        value: str,
        debug: bool,
        hx: bool,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        person = _person()
        stored = person.password
        data = {key: OLD if key == "old_password" else CHOSEN for key in _data()}
        data[field] = value
        caplog.set_level(logging.DEBUG)
        with override_settings(DEBUG=debug):
            response = self._post(person, data, hx)

        person.refresh_from_db()
        html = _page(response)
        assert response.status_code == 422
        assert NULL_CHARACTERS in html
        assert SECRET not in html
        assert PASSWORD_UPDATED not in html
        assert person.password == stored
        assert SECRET not in caplog.text

    @pytest.mark.parametrize(
        "value",
        [SECRET + "\t", SECRET + "\u200d", SECRET + "\u200c", SECRET + "\u00ad", "k" * 5000],
    )
    def test_a_password_signup_accepts_is_set_and_not_echoed(
        self, value: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        person = _person()
        caplog.set_level(logging.DEBUG)

        response = self._post(person, _data(current=OLD, new=value, confirm=value), hx=True)

        person.refresh_from_db()
        html = _page(response)
        assert response.status_code == 200
        assert person.check_password(value)
        assert value not in html
        assert "can't contain control characters" not in html
        assert "Enter a shorter password." not in html
        assert value not in caplog.text

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    def test_a_value_error_while_reading_the_form_is_a_validation_error(
        self, debug: bool, hx: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        person = _person()

        def blow_up(self: CharField, value: object) -> str:
            raise ValueError(str(value))

        monkeypatch.setattr(CharField, "to_python", blow_up)
        with override_settings(DEBUG=debug):
            response = self._post(person, _data(current=SECRET, new=SECRET, confirm=SECRET), hx)

        html = _page(response)
        assert response.status_code == 422
        assert "This password can't be used." in html
        assert SECRET not in html

    @staticmethod
    def _fail_loading_the_person(monkeypatch: pytest.MonkeyPatch) -> None:
        def get_user(user_id: int) -> None:
            raise DatabaseError("connection lost")

        monkeypatch.setattr(account_gateway, "get_user", get_user)

    @staticmethod
    def _fail_checking_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
        def password_matches(user: User, raw_password: str) -> bool:
            raise DatabaseError("connection lost")

        monkeypatch.setattr(account_gateway, "password_matches", password_matches)

    @staticmethod
    def _fail_storing_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
        real_execute = CursorWrapper.execute

        def execute(self: CursorWrapper, sql: str, params: "_ExecuteParameters" = None) -> object:
            if sql.startswith("UPDATE") and "password" in sql:
                raise DatabaseError("connection lost")
            return real_execute(self, sql, params)

        monkeypatch.setattr(CursorWrapper, "execute", execute)

    @pytest.mark.parametrize("debug", [True, False])
    @pytest.mark.parametrize(
        ("fail", "frame"),
        [
            ("_fail_loading_the_person", "get_user"),
            ("_fail_checking_the_password", "password_matches"),
            ("_fail_storing_the_password", "set_password"),
        ],
    )
    def test_an_error_report_hides_the_posted_passwords(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        debug: bool,
        fail: str,
        frame: str,
    ) -> None:
        person = _person()
        stored = person.password
        getattr(self, fail)(monkeypatch)
        reports: list[str] = []

        def report(sender: object, request: HttpRequest, **kwargs: object) -> None:
            reporter = ExceptionReporter(request, *sys.exc_info())
            reports.append(reporter.get_traceback_text() + reporter.get_traceback_html())

        got_request_exception.connect(report)
        caplog.set_level(logging.DEBUG)
        # Saving only runs after the current password checks out. The secret
        # is the new password, which is what the hasher and the UPDATE hold.
        posted = _data(current=SECRET, new=SECRET, confirm=SECRET)
        if fail == "_fail_storing_the_password":
            posted = _data(current=OLD, new=SECRET, confirm=SECRET)
        try:
            with override_settings(DEBUG=debug):
                response = self._post(person, posted, hx=False)
        finally:
            got_request_exception.disconnect(report)

        person.refresh_from_db()
        assert response.status_code == 500
        assert SECRET not in _page(response)
        (text,) = reports
        assert "connection lost" in text
        assert frame in text
        assert SECRET not in text
        assert person.password == stored
        assert SECRET not in caplog.text

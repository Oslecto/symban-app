import sys

import pytest
from django.core import mail
from django.core.cache import caches
from django.core.signals import got_request_exception
from django.db import DatabaseError
from django.http import HttpRequest
from django.test import Client, override_settings
from django.utils.timezone import now
from django.views.debug import ExceptionReporter

from apps.accounts._email_change_helpers import PASSWORD, a_person, token_in
from apps.accounts.gateways import email_change_gateway
from apps.accounts.models import PendingEmailChange

HTMX = {"HX-Request": "true"}
ACCOUNT = "/settings/account/"
EMAIL = "/settings/account/email/"
RESEND = "/settings/account/email/resend/"
CANCEL = "/settings/account/email/cancel/"
CONFIRM = "/settings/account/email/confirm/"
NEW = "bia@example.com"
WRONG_PASSWORD = "wrong"  # pragma: allowlist secret (a test fixture)
SECRET = "pw-" + "marker-" + "k" * 24  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def _fresh_attempts() -> None:
    caches["ratelimit"].clear()


def _login_status(email: str, password: str = PASSWORD) -> int:
    return Client().post("/login/", {"email": email, "password": password}).status_code


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailChangePage:
    def test_anonymous_requests_are_sent_to_login(self, client: Client) -> None:
        assert client.post(EMAIL).status_code == 302
        assert client.post(RESEND)["Location"].startswith("/login/")
        assert client.post(CANCEL)["Location"].startswith("/login/")
        confirm = client.get(CONFIRM + "whatever/")
        assert confirm.status_code == 302
        assert confirm["Location"].endswith("/settings/account/email/confirm/")

    def test_the_form_posts_only_the_signed_in_persons_email(self, client: Client) -> None:
        ana = a_person()
        bia = a_person(email="bia.other@example.com", password="other-secret")
        client.force_login(ana)

        response = client.post(
            EMAIL, {"new_email": NEW, "current_password": PASSWORD, "user_id": bia.pk}, headers=HTMX
        )

        bia.refresh_from_db()
        ana.refresh_from_db()
        html = response.content.decode()
        assert response.status_code == 200
        assert f">{NEW}</span> to confirm this change." in html
        assert "Your current email still works until then." in html
        assert ">Resend confirmation</button>" in html
        assert ">Cancel change</button>" in html
        assert "Confirmation sent to" in html
        assert 'type="password"' not in html or 'value="' + PASSWORD not in html
        assert ana.email == "ana@example.com"
        assert bia.email == "bia.other@example.com"
        assert PendingEmailChange.objects.get().user_id == ana.pk

    def test_without_javascript_the_page_says_the_confirmation_was_sent(
        self, client: Client
    ) -> None:
        client.force_login(a_person())

        response = client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD}, follow=True)

        assert response.redirect_chain == [(ACCOUNT, 302)]
        html = response.content.decode()
        assert f">{NEW}</span> to confirm this change." in html
        assert "Confirmation sent to bia@example.com." in html

    def test_post_without_the_csrf_token_is_refused(self) -> None:
        person = a_person()
        client = Client(enforce_csrf_checks=True)
        client.force_login(person)

        response = client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD})

        assert response.status_code == 403
        assert PendingEmailChange.objects.count() == 0

    def test_validation_stops_at_the_first_problem(self, client: Client) -> None:
        client.force_login(a_person())
        a_person(email=NEW)

        blank = client.post(
            EMAIL, {"new_email": "  ", "current_password": WRONG_PASSWORD}, headers=HTMX
        )
        bad = client.post(
            EMAIL, {"new_email": "not-an-email", "current_password": WRONG_PASSWORD}, headers=HTMX
        )
        same = client.post(
            EMAIL, {"new_email": "ANA@example.com", "current_password": ""}, headers=HTMX
        )
        empty_pw = client.post(EMAIL, {"new_email": NEW, "current_password": ""}, headers=HTMX)
        wrong = client.post(
            EMAIL, {"new_email": NEW, "current_password": WRONG_PASSWORD}, headers=HTMX
        )
        taken = client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD}, headers=HTMX)

        assert "Enter the new email." in blank.content.decode()
        assert "incorrect" not in blank.content.decode()
        assert "Enter a valid email address." in bad.content.decode()
        assert "incorrect" not in bad.content.decode()
        assert "This is already your email." in same.content.decode()
        assert "Enter your current password." not in same.content.decode()
        assert "Enter your current password." in empty_pw.content.decode()
        assert "Your current password is incorrect." in wrong.content.decode()
        assert "can't be used" not in wrong.content.decode()
        assert "Try a different address." in taken.content.decode()
        assert "already taken" not in taken.content.decode()
        assert PASSWORD not in taken.content.decode()
        assert all(
            response.status_code == 422 for response in (blank, bad, same, empty_pw, wrong, taken)
        )

    def test_the_new_address_cannot_sign_in_until_the_link_is_opened(self, client: Client) -> None:
        person = a_person()
        client.force_login(person)
        client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD})

        assert _login_status("ana@example.com") == 302
        assert _login_status(NEW) == 200

    def test_resend_retires_the_old_link_and_cancel_deletes_it(self, client: Client) -> None:
        person = a_person()
        client.force_login(person)
        client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD}, headers=HTMX)
        old = token_in(mail.outbox[0])

        resent = client.post(RESEND, headers=HTMX)

        new = token_in(mail.outbox[1])
        assert "We sent a new link" in resent.content.decode()
        assert "can't be used" in client.get(f"{CONFIRM}{old}/", follow=True).content.decode()
        assert "Email updated" in Client().get(f"{CONFIRM}{new}/", follow=True).content.decode()

        person.refresh_from_db()
        person.email = "ana@example.com"
        person.save(update_fields=["email"])
        PendingEmailChange.objects.all().delete()
        mail.outbox.clear()
        client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD}, headers=HTMX)
        token = token_in(mail.outbox[0])
        cancelled = client.post(CANCEL, headers=HTMX)
        assert "Email change cancelled" in cancelled.content.decode()
        assert "Update email" in cancelled.content.decode()
        assert "can't be used" in client.get(f"{CONFIRM}{token}/", follow=True).content.decode()
        person.refresh_from_db()
        assert person.email == "ana@example.com"

    def test_confirming_updates_the_login_email_for_someone_who_is_signed_out(self) -> None:
        person = a_person()
        client = Client()
        client.force_login(person)
        client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD})
        token = token_in(mail.outbox[0])
        client.logout()

        opened = Client().get(f"{CONFIRM}{token}/", follow=True)

        html = opened.content.decode()
        person.refresh_from_db()
        assert person.email == NEW
        assert "Email updated" in html
        assert "Your email was updated to" in html and NEW in html
        assert "You can now sign in with this address." in html
        assert "Go to Account settings" in html
        assert token not in html
        assert mail.outbox[-1].to == ["ana@example.com"]
        assert "Your sign-in email was changed" in mail.outbox[-1].body
        assert token not in mail.outbox[-1].body
        assert _login_status(NEW) == 302
        assert _login_status("ana@example.com") == 200
        signed_in = Client()
        signed_in.force_login(person)
        account = signed_in.get(ACCOUNT).content.decode()
        assert NEW in account
        assert (
            "Check "
            not in account.split('id="account-email"', 1)[1].split(
                'id="account-password-heading"', 1
            )[0]
        )

    def test_expired_used_and_superseded_links_look_the_same(self, client: Client) -> None:
        person = a_person()
        client.force_login(person)
        client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD})
        token = token_in(mail.outbox[0])
        PendingEmailChange.objects.update(expires_at=now())

        expired = Client().get(f"{CONFIRM}{token}/", follow=True).content.decode()

        assert "This link can't be used" in expired
        assert "Your email hasn't changed." in expired
        assert "Go to Account settings" in expired
        assert token not in expired
        assert NEW not in expired
        person.refresh_from_db()
        assert person.email == "ana@example.com"
        assert "Check " in client.get(ACCOUNT).content.decode()

    def test_five_wrong_passwords_stop_the_form(self, client: Client) -> None:
        client.force_login(a_person())
        for _ in range(5):
            refused = client.post(
                EMAIL, {"new_email": NEW, "current_password": WRONG_PASSWORD}, headers=HTMX
            )
            assert refused.status_code == 422
            assert "Your current password is incorrect." in refused.content.decode()
        blocked = client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD}, headers=HTMX)
        assert "Too many attempts. Try again later." in blocked.content.decode()
        assert PendingEmailChange.objects.count() == 0


def _post(person_id: int, data: dict[str, str], hx: bool, debug: bool) -> object:
    client = Client(raise_request_exception=False)
    from django.contrib.auth.models import User

    client.force_login(User.objects.get(pk=person_id))
    headers = HTMX if hx else {}
    with override_settings(DEBUG=debug):
        return client.post(EMAIL, data, headers=headers)


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailChangeDoesNotEchoSecrets:
    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    def test_a_nul_in_the_email_is_a_validation_error(self, hx: bool, debug: bool) -> None:
        person = a_person()
        response = _post(
            person.pk,
            {"new_email": "bia@example.com\x00", "current_password": SECRET},
            hx,
            debug,
        )
        html = response.content.decode()  # type: ignore[attr-defined]  # test client response
        assert response.status_code == 422  # type: ignore[attr-defined]  # test client response
        assert "Enter a valid email address." in html
        assert SECRET not in html and "\x00" not in html
        assert PendingEmailChange.objects.count() == 0

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    def test_a_nul_in_the_password_is_a_validation_error(self, hx: bool, debug: bool) -> None:
        person = a_person()
        response = _post(
            person.pk, {"new_email": NEW, "current_password": SECRET + "\x00"}, hx, debug
        )
        html = response.content.decode()  # type: ignore[attr-defined]  # test client response
        assert response.status_code == 422  # type: ignore[attr-defined]  # test client response
        assert "incorrect" in html
        assert SECRET not in html and "\x00" not in html

    @pytest.mark.parametrize("hx", [False, True])
    @pytest.mark.parametrize("debug", [True, False])
    def test_a_control_character_and_a_huge_value_are_refused(self, hx: bool, debug: bool) -> None:
        person = a_person()
        control = _post(
            person.pk,
            {"new_email": "bia\u200b@example.com", "current_password": SECRET},
            hx,
            debug,
        )
        huge = _post(
            person.pk,
            {"new_email": "a" * 300 + SECRET, "current_password": "x" * 5000},
            hx,
            debug,
        )
        for response in (control, huge):
            html = response.content.decode()  # type: ignore[attr-defined]  # test client response
            assert response.status_code == 422  # type: ignore[attr-defined]  # test client response
            assert SECRET not in html
            assert "Enter a valid email address." in html

    @pytest.mark.parametrize("debug", [True, False])
    @pytest.mark.parametrize(
        "where",
        ["before-the-password-is-copied", "after-the-password-is-stored-locally"],
    )
    def test_an_error_report_hides_the_current_password(
        self, monkeypatch: pytest.MonkeyPatch, debug: bool, where: str
    ) -> None:
        person = a_person(password=SECRET)
        if where == "before-the-password-is-copied":

            def database_down(user: object) -> None:
                raise DatabaseError("connection lost")

            monkeypatch.setattr("apps.accounts.views.person_from_user", database_down)
        else:

            def database_down_later(*_args: object, **_kwargs: object) -> None:
                raise DatabaseError("connection lost")

            monkeypatch.setattr(email_change_gateway, "create_pending", database_down_later)

        reports: list[str] = []

        def report(sender: object, request: HttpRequest, **kwargs: object) -> None:
            reporter = ExceptionReporter(request, *sys.exc_info())
            reports.append(reporter.get_traceback_text() + reporter.get_traceback_html())

        got_request_exception.connect(report)
        try:
            with override_settings(DEBUG=debug):
                response = _post(
                    person.pk, {"new_email": NEW, "current_password": SECRET}, hx=False, debug=debug
                )
        finally:
            got_request_exception.disconnect(report)

        assert response.status_code == 500  # type: ignore[attr-defined]  # test client response
        (text,) = reports
        assert "connection lost" in text
        assert SECRET not in text
        assert SECRET not in response.content.decode()  # type: ignore[attr-defined]  # test client response

    def test_an_error_report_hides_the_confirmation_token(
        self, client: Client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        person = a_person()
        client.force_login(person)
        client.post(EMAIL, {"new_email": NEW, "current_password": PASSWORD})
        token = token_in(mail.outbox[0])
        client.get(f"{CONFIRM}{token}/")

        def database_down(*_args: object, **_kwargs: object) -> None:
            raise DatabaseError("connection lost")

        monkeypatch.setattr(email_change_gateway, "set_login_email", database_down)
        reports: list[str] = []

        def report(sender: object, request: HttpRequest, **kwargs: object) -> None:
            reporter = ExceptionReporter(request, *sys.exc_info())
            reports.append(reporter.get_traceback_text() + reporter.get_traceback_html())

        opener = Client(raise_request_exception=False)
        opener.cookies.load(client.cookies)
        got_request_exception.connect(report)
        try:
            with override_settings(DEBUG=False):
                response = opener.get(CONFIRM)
        finally:
            got_request_exception.disconnect(report)

        assert response.status_code == 500
        (text,) = reports
        assert "connection lost" in text
        assert token not in text
        assert token not in response.content.decode()
        person.refresh_from_db()
        assert person.email == "ana@example.com"

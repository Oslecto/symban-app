import re
from typing import Any

import pytest
from django.core import mail
from django.test import Client
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.accounts._reset_helpers import OLD_PASSWORD, a_user
from apps.accounts.models import PasswordResetEmail

NEW_PASSWORD = "A-fresh-pass-for-tests-2"  # pragma: allowlist secret
RESET = "/password-reset/"
DONE = "/password-reset/sent/"
COMPLETE = "/password-reset/done/"


@pytest.fixture(autouse=True)
def email_on(settings: Any) -> None:
    settings.PUBLIC_BASE_URL = "https://symban.app"


def ask_for_a_link(
    client: Client, capture: DjangoCaptureOnCommitCallbacks, email: str = "ana@example.com"
) -> Any:
    # Dev settings run the django-q job inline once the request commits.
    with capture(execute=True):
        return client.post(RESET, {"email": email})


def the_emailed_path() -> str:
    [sent] = mail.outbox
    [link] = re.findall(r"https://symban\.app(/password-reset/\S+/)", str(sent.body))
    return link


def set_password_form(client: Client, path: str) -> str:
    """Open the emailed link: Django moves the token into the session and
    redirects to a URL without it."""
    response = client.get(path)
    assert response.status_code == 302
    return str(response["Location"])


@pytest.mark.integration
@pytest.mark.django_db
class TestFullFlow:
    def test_request_email_new_password_and_sign_in_with_it(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ana = a_user()

        response = ask_for_a_link(client, django_capture_on_commit_callbacks)
        assert (response.status_code, response["Location"]) == (302, DONE)

        form_url = set_password_form(client, the_emailed_path())
        assert "set-password" in form_url
        page = client.get(form_url).content.decode()
        assert "For ana@example.com" in page

        response = client.post(
            form_url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD}
        )
        assert (response.status_code, response["Location"]) == (302, COMPLETE)
        # No automatic sign-in (approval #45, decision 9): the person signs in.
        assert "_auth_user_id" not in client.session

        ana.refresh_from_db()
        assert ana.check_password(NEW_PASSWORD) is True
        assert (
            Client()
            .post("/login/", {"email": "ana@example.com", "password": NEW_PASSWORD})
            .status_code
            == 302
        )

    def test_other_signed_in_devices_are_signed_out(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ana = a_user()
        laptop = Client()
        laptop.force_login(ana)
        ask_for_a_link(client, django_capture_on_commit_callbacks)
        form_url = set_password_form(client, the_emailed_path())

        client.post(form_url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})

        # Signed out: the app sends them to sign in (K183: `/` is the site for all).
        assert laptop.get("/boards/")["Location"] == "/login/?next=/boards/"

    def test_the_link_works_once(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        a_user()
        ask_for_a_link(client, django_capture_on_commit_callbacks)
        path = the_emailed_path()
        form_url = set_password_form(client, path)
        client.post(form_url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})

        page = Client().get(path)

        assert page.status_code == 200
        assert "This link no longer works" in page.content.decode()

    def test_the_link_expires_after_an_hour(
        self,
        client: Client,
        settings: Any,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        a_user()
        ask_for_a_link(client, django_capture_on_commit_callbacks)
        path = the_emailed_path()
        # The token carries its own timestamp; a shorter timeout makes the
        # same token an hour-old one without moving the clock.
        settings.PASSWORD_RESET_TIMEOUT = -1

        assert "This link no longer works" in client.get(path).content.decode()

    def test_a_tampered_link_says_the_same(self, client: Client) -> None:
        a_user()

        page = client.get("/password-reset/MQ/not-a-token/")

        assert "This link no longer works" in page.content.decode()

    def test_a_weak_password_is_refused_by_the_validators(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ana = a_user()
        ask_for_a_link(client, django_capture_on_commit_callbacks)
        form_url = set_password_form(client, the_emailed_path())

        response = client.post(form_url, {"new_password1": "12345678", "new_password2": "12345678"})

        assert response.status_code == 200
        assert "This password is entirely numeric." in response.content.decode()
        ana.refresh_from_db()
        assert ana.check_password(OLD_PASSWORD) is True

    def test_a_weak_password_marks_the_first_field_too(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        # Django puts the validators' errors on new_password2; the password
        # to fix is the first field, so it is invalid and points at them too.
        a_user()
        ask_for_a_link(client, django_capture_on_commit_callbacks)
        form_url = set_password_form(client, the_emailed_path())

        html = client.post(
            form_url, {"new_password1": "12345678", "new_password2": "12345678"}
        ).content.decode()

        [first] = re.findall(r'<input name="new_password1"[^>]*>', html)
        assert 'aria-invalid="true"' in first
        assert 'aria-describedby="id_new_password1-help id_new_password2-error"' in first
        assert "border-err" in first

    def test_untouched_first_field_is_not_invalid(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        a_user()
        ask_for_a_link(client, django_capture_on_commit_callbacks)
        form_url = set_password_form(client, the_emailed_path())

        [first] = re.findall(
            r'<input name="new_password1"[^>]*>', client.get(form_url).content.decode()
        )

        assert "aria-invalid" not in first
        assert 'aria-describedby="id_new_password1-help"' in first


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestPage:
    def test_renders_the_email_form(self, client: Client) -> None:
        html = client.get(RESET).content.decode()

        assert '<h1 id="page-title"' in html
        assert 'autocomplete="email"' in html
        assert "Send reset link" in html

    @pytest.mark.parametrize("email", ["nobody@example.com", "ana@example.com"])
    def test_answers_the_same_whether_or_not_the_account_exists(
        self,
        client: Client,
        email: str,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        a_user("ana@example.com")

        response = ask_for_a_link(client, django_capture_on_commit_callbacks, email)

        assert (response.status_code, response["Location"]) == (302, DONE)

    def test_a_malformed_email_is_a_field_error(self, client: Client) -> None:
        response = client.post(RESET, {"email": "ana@example"})

        html = response.content.decode()
        assert response.status_code == 200
        assert 'aria-invalid="true"' in html
        assert "Enter a valid email address." in html
        assert PasswordResetEmail.objects.count() == 0

    def test_the_sent_page_does_not_repeat_the_email(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        a_user()
        ask_for_a_link(client, django_capture_on_commit_callbacks)

        html = client.get(DONE).content.decode()

        assert "Check your email" in html
        assert "expires in 1 hour" in html
        assert "ana@example.com" not in html


@pytest.mark.integration
@pytest.mark.django_db
class TestOff:
    @pytest.mark.parametrize("path", [RESET, DONE, COMPLETE, "/password-reset/MQ/x/"])
    def test_every_page_is_404_without_email(
        self, client: Client, settings: Any, path: str
    ) -> None:
        settings.MAILERS = {}

        assert client.get(path).status_code == 404

    def test_the_login_page_hides_the_link_without_email(
        self, client: Client, settings: Any
    ) -> None:
        settings.MAILERS = {}

        assert "Forgot password?" not in client.get("/login/").content.decode()

    def test_the_login_page_links_to_the_form(self, client: Client) -> None:
        html = client.get("/login/").content.decode()

        assert f'href="{RESET}"' in html
        # After the button: the tab order stays email, password, Sign in, Forgot.
        assert html.index("Sign in</button>") < html.index("Forgot password?")


@pytest.mark.integration
@pytest.mark.django_db
def test_a_signed_in_person_can_open_the_pages_too(client: Client) -> None:
    client.force_login(a_user())

    assert client.get(RESET).status_code == 200


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("path", "title"),
    [(RESET, "Reset password"), (DONE, "Check your email"), (COMPLETE, "Password set")],
)
def test_page_titles_carry_the_brand(client: Client, path: str, title: str) -> None:
    assert f"<title>{title} · Symban</title>" in client.get(path).content.decode()

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.workspaces.factories import UserFactory
from core._brand_helpers import assert_beta_beside_the_logo_link

HTMX = {"HX-Request": "true"}
ACCOUNT = "/settings/account/"
RENAME = "/settings/account/name/"


def _person(**kwargs: str) -> User:
    person = UserFactory.create(
        email=kwargs.get("email", "ana@example.com"),
        first_name=kwargs.get("first_name", "Ana"),
        last_name=kwargs.get("last_name", "Lima"),
    )
    person.set_password("secret")
    person.save()
    return person


@pytest.mark.integration
@pytest.mark.django_db
class TestAccountPage:
    def test_anonymous_is_sent_to_login(self, client: Client) -> None:
        response = client.get(ACCOUNT)

        assert response.status_code == 302
        assert response["Location"] == "/login/?next=/settings/account/"

    def test_signed_in_person_sees_their_name_and_the_settings_chrome(self, client: Client) -> None:
        client.force_login(_person())

        html = client.get(ACCOUNT).content.decode()

        assert "<title>Account settings · Settings · Symban</title>" in html
        # K183: the brand goes to the app's home, not the site.
        assert '<a href="/boards/" class="font-semibold tracking-tight">Symban</a>' in html
        # K419: a page of the Settings hub, named "Account settings" everywhere.
        assert (
            '<a href="/settings/" class="truncate hover:text-text hover:underline">Settings</a>'
            in html
        )
        assert (
            '<h1 class="text-xl font-semibold tracking-[-0.02em] text-text">Account settings</h1>'
            in html
        )
        assert "Changes here apply only to your own account." in html
        assert 'id="account-name"' in html
        assert 'value="Ana Lima"' in html
        assert ">Save name</button>" in html
        assert 'aria-current="page"' in html
        assert "Account settings" in html
        # Sign-out, photo upload (K219.3; no photo, so no remove), name,
        # notifications (K232.1), email and password.
        assert html.count("<form") == 6
        assert 'action="/settings/account/name/"' in html
        assert 'action="/settings/account/email/"' in html
        assert 'action="/settings/account/password/"' in html
        assert ">Update email</button>" in html
        assert ">Update password</button>" in html

    def test_shows_beta_under_the_logo(self, client: Client) -> None:
        # K255; since K419 the Settings hub's header, base.html's brand.
        client.force_login(_person())

        html = client.get(ACCOUNT).content.decode()

        assert_beta_beside_the_logo_link(html, "text")

    def test_menu_on_an_app_page_opens_account_settings(self, client: Client) -> None:
        client.force_login(_person())

        html = client.get("/boards/welcome/").content.decode()

        assert 'href="/settings/account/"' in html
        assert "Account settings" in html
        assert 'aria-disabled="true"' not in html


@pytest.mark.integration
@pytest.mark.django_db
class TestRename:
    def test_saves_the_name_and_refreshes_the_menu_without_logout(self, client: Client) -> None:
        person = _person()
        client.force_login(person)
        password = person.password

        response = client.post(RENAME, {"name": "  Rita   A. \n Moraes "}, headers=HTMX)

        person.refresh_from_db()
        html = response.content.decode()
        assert response.status_code == 200
        assert (person.first_name, person.last_name, person.email, person.password) == (
            "Rita A. Moraes",
            "",
            "ana@example.com",
            password,
        )
        assert 'value="Rita A. Moraes"' in html
        assert "Name saved" in html
        assert "Your name was updated." in html
        assert 'aria-live="polite"' in html
        assert 'id="account-menu"' in html
        assert 'hx-swap-oob="true"' in html
        assert 'aria-label="Account menu for Rita A. Moraes"' in html
        assert ">RM</span>" in html
        assert client.get("/boards/welcome/").content.decode().count("Rita A. Moraes") >= 1

    def test_a_posted_user_id_does_not_rename_anyone_else(self, client: Client) -> None:
        ana = _person()
        bia = _person(email="bia@example.com", first_name="Bia", last_name="Costa")
        client.force_login(ana)

        client.post(RENAME, {"name": "Ada Lovelace", "user_id": bia.pk}, headers=HTMX)

        bia.refresh_from_db()
        ana.refresh_from_db()
        assert ana.first_name == "Ada Lovelace"
        assert (bia.first_name, bia.last_name) == ("Bia", "Costa")

    def test_blank_name_is_refused_inline_and_nothing_is_saved(self, client: Client) -> None:
        person = _person()
        client.force_login(person)

        response = client.post(RENAME, {"name": "   "}, headers=HTMX)

        person.refresh_from_db()
        html = response.content.decode()
        assert response.status_code == 422
        assert "Enter your name." in html
        assert 'aria-invalid="true"' in html
        assert "Your name was updated." not in html
        assert (person.first_name, person.last_name) == ("Ana", "Lima")

    def test_blank_name_without_javascript_redisplays_the_page(self, client: Client) -> None:
        person = _person()
        client.force_login(person)

        response = client.post(RENAME, {"name": " "})

        person.refresh_from_db()
        html = response.content.decode()
        assert response.status_code == 422
        assert "Enter your name." in html
        assert "<h1" in html
        assert person.first_name == "Ana"

    def test_overlong_name_is_refused_inline(self, client: Client) -> None:
        person = _person()
        client.force_login(person)

        response = client.post(RENAME, {"name": "n" * 151}, headers=HTMX)

        person.refresh_from_db()
        assert response.status_code == 422
        assert "150" in response.content.decode()
        assert person.first_name == "Ana"

    def test_without_javascript_the_name_is_saved_and_the_page_says_so(
        self, client: Client
    ) -> None:
        person = _person()
        client.force_login(person)

        response = client.post(RENAME, {"name": "Ada Lovelace"}, follow=True)

        person.refresh_from_db()
        assert person.first_name == "Ada Lovelace"
        assert response.redirect_chain == [(ACCOUNT, 302)]
        assert "Your name was updated." in response.content.decode()

    def test_post_without_the_csrf_token_is_refused(self) -> None:
        person = _person()
        client = Client(enforce_csrf_checks=True)
        client.force_login(person)

        response = client.post(RENAME, {"name": "Ada Lovelace"})

        person.refresh_from_db()
        assert response.status_code == 403
        assert person.first_name == "Ana"

    def test_anonymous_post_is_sent_to_login(self, client: Client) -> None:
        response = client.post(RENAME, {"name": "Ada"})

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

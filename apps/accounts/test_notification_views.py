"""Account → Notifications (K232.1): the person's own choice, saved by
POST /settings/account/notifications/. Asking the browser for permission is
the page script's job (proved in a browser); the server only stores the
choice."""

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.workspaces.factories import MembershipFactory
from apps.workspaces.models import Membership

HTMX = {"HX-Request": "true"}
ACCOUNT = "/settings/account/"
SAVE = "/settings/account/notifications/"


def _member(**kwargs: object) -> Membership:
    membership: Membership = MembershipFactory.create(**kwargs)
    return membership


def _signed_in(client: Client, **kwargs: bool) -> Membership:
    membership = _member(**kwargs)
    client.force_login(membership.user)
    return membership


def _choice(membership: Membership) -> tuple[bool, bool]:
    membership.refresh_from_db()
    return (membership.notify_browser, membership.notify_sound)


@pytest.mark.integration
@pytest.mark.django_db
class TestNotificationsSection:
    def test_shows_the_section_with_the_defaults(self, client: Client) -> None:
        _signed_in(client)

        html = client.get(ACCOUNT).content.decode()

        assert '<section id="notifications"' in html
        assert ">Notifications</h2>" in html
        assert (
            "While a board is open, Symban can let you know when someone mentions you "
            "on one of its cards or an agent asks for your approval on one."
        ) in html
        assert (
            'id="notify-browser" type="checkbox" aria-describedby="notify-browser-help" '
            "data-notify-browser>"
        ) in html
        assert "Shown only while the tab is in the background.</p>" in html
        # K238.2: the sound stands on its own, without browser notifications.
        assert (
            'id="notify-sound" type="checkbox" aria-describedby="notify-sound-help" '
            "data-notify-sound checked>"
        ) in html
        assert "data-notify-test>Test sound</button>" in html
        assert "A chime right away, whether the tab is in front or in the background.</p>" in html
        assert 'name="browser" value="0"' in html
        assert 'name="sound" value="1"' in html
        assert "Turn on JavaScript to use browser notifications." in html
        assert 'src="/static/js/chime.js"' in html
        assert 'src="/static/accounts/notifications.js"' in html

    def test_shows_what_the_person_saved(self, client: Client) -> None:
        _signed_in(client, notify_browser=True, notify_sound=False)

        html = client.get(ACCOUNT).content.decode()

        assert 'aria-describedby="notify-browser-help" data-notify-browser checked>' in html
        assert 'aria-describedby="notify-sound-help" data-notify-sound>' in html
        assert "data-notify-test>Test sound</button>" in html
        assert 'name="browser" value="1"' in html
        assert 'name="sound" value="0"' in html

    def test_sits_between_profile_and_email(self, client: Client) -> None:
        _signed_in(client)

        html = client.get(ACCOUNT).content.decode()

        profile = html.index('id="account-profile"')
        notifications = html.index('<section id="notifications"')
        email = html.index('id="account-email"')
        assert profile < notifications < email


@pytest.mark.integration
@pytest.mark.django_db
class TestSaveNotifications:
    def test_turning_on_saves_and_says_so(self, client: Client) -> None:
        membership = _signed_in(client)

        response = client.post(SAVE, {"browser": "1", "sound": "1"}, headers=HTMX)

        html = response.content.decode()
        assert response.status_code == 200
        assert _choice(membership) == (True, True)
        assert html.startswith('<section id="notifications"')
        assert "data-notify-browser checked>" in html
        assert '<div id="toasts" hx-swap-oob="innerHTML">' in html
        assert "Notifications on</p>" in html

    def test_turning_the_sound_off_keeps_notifications_on(self, client: Client) -> None:
        membership = _signed_in(client, notify_browser=True)

        html = client.post(SAVE, {"browser": "1", "sound": "0"}, headers=HTMX).content.decode()

        assert _choice(membership) == (True, False)
        assert "Notifications on, without sound</p>" in html

    def test_the_sound_alone_says_so(self, client: Client) -> None:
        membership = _signed_in(client)

        html = client.post(SAVE, {"browser": "0", "sound": "1"}, headers=HTMX).content.decode()

        assert _choice(membership) == (False, True)
        assert "Sound on, without browser notifications</p>" in html

    def test_turning_off_keeps_the_sound_choice(self, client: Client) -> None:
        membership = _signed_in(client, notify_browser=True, notify_sound=False)

        html = client.post(SAVE, {"browser": "0", "sound": "0"}, headers=HTMX).content.decode()

        assert _choice(membership) == (False, False)
        assert "Notifications off</p>" in html

    def test_without_htmx_goes_back_to_the_page(self, client: Client) -> None:
        membership = _signed_in(client)

        response = client.post(SAVE, {"browser": "1", "sound": "1"})

        assert response.status_code == 302
        assert response["Location"] == "/settings/account/#notifications"
        assert _choice(membership) == (True, True)

    @pytest.mark.parametrize(
        "data",
        [{}, {"browser": "1"}, {"browser": "yes", "sound": "1"}, {"browser": "1", "sound": ""}],
    )
    def test_refuses_a_bad_post_and_keeps_the_choice(
        self, client: Client, data: dict[str, str]
    ) -> None:
        membership = _signed_in(client, notify_browser=True, notify_sound=False)

        response = client.post(SAVE, data, headers=HTMX)

        assert response.status_code == 400
        assert _choice(membership) == (True, False)

    def test_changes_only_the_signed_in_person(self, client: Client) -> None:
        ana = _signed_in(client)
        bia = _member(workspace=ana.workspace)

        client.post(SAVE, {"browser": "1", "sound": "0"}, headers=HTMX)

        assert _choice(bia) == (False, True)
        assert _choice(ana) == (True, False)

    def test_anonymous_is_sent_to_login(self, client: Client) -> None:
        response = client.post(SAVE, {"browser": "1", "sound": "1"})

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

    def test_get_is_not_allowed(self, client: Client) -> None:
        _signed_in(client)

        assert client.get(SAVE).status_code == 405


@pytest.mark.integration
@pytest.mark.django_db
def test_signing_in_needs_no_choice(client: Client) -> None:
    """A person with no workspace yet sees the defaults (the page creates
    the workspace only when something is saved)."""
    person = User.objects.create_user("solo", "solo@example.com", "secret")
    client.force_login(person)

    html = client.get(ACCOUNT).content.decode()

    assert 'aria-describedby="notify-browser-help" data-notify-browser>' in html

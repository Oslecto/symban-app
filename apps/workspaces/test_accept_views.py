"""The accept page behind the emailed invite link (K141.3)."""

import re
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.analytics._outbox_helpers import analytics_on, recorded
from apps.analytics.domain.events import SIGNUP_COMPLETED
from apps.workspaces._accept_helpers import (
    INVITED,
    Invited,
    a_user,
    membership_of,
    own_workspace,
    status_of,
    workspace_exists,
)
from apps.workspaces._invitations_helpers import expire, set_fields
from apps.workspaces.domain.entities import Role
from core.page_views import DEVICE_COOKIE

PAGE = "/invite/accept/"
SWITCH = "/invite/accept/switch/"
PASSWORD = "a-long-passphrase-9"  # pragma: allowlist secret
LIKE_THE_EMAIL = "ana@example.com1"  # pragma: allowlist secret
DEAD = "This invite no longer works"
SESSION_KEY = "workspaces.invitation_token"


@pytest.fixture
def ws(db: None, settings: Any) -> Invited:
    settings.INVITATIONS_ENABLED = True
    settings.PUBLIC_BASE_URL = "https://symban.example"
    return Invited()


def _opened(ws: Invited, client: Client | None = None) -> Client:
    """A client that followed the emailed link."""
    client = client or Client()
    client.get(f"/invite/{ws.token}/")
    return client


def _signed_in(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _card(response: Any) -> str:
    """The page's card, where every screen's text is. Any: a test response."""
    html: str = response.content.decode()
    match = re.search(r'<section [^>]*aria-labelledby="page-title".*?</section>', html, re.S)
    assert match is not None
    return match.group(0)


def _workspace_name(ws: Invited) -> str:
    return ws.task.column.board.workspace.name


@pytest.mark.integration
class TestOff:
    def test_every_url_is_not_found(self, ws: Invited, settings: Any) -> None:
        client = _opened(ws)
        settings.INVITATIONS_ENABLED = False

        responses = [
            Client().get(f"/invite/{ws.token}/"),
            client.get(PAGE),
            client.post(PAGE, {"name": "Ana", "password": PASSWORD}),
            client.post(SWITCH),
        ]

        assert [r.status_code for r in responses] == [404, 404, 404, 404]
        assert status_of(ws.invitation) == "pending"


@pytest.mark.integration
class TestTheLink:
    def test_moves_the_token_to_the_session_and_off_the_url(self, ws: Invited) -> None:
        client = Client()

        response = client.get(f"/invite/{ws.token}/")

        assert (response.status_code, response["Location"]) == (302, PAGE)
        assert client.session[SESSION_KEY] == ws.token
        page = client.get(PAGE)
        assert ws.token not in page.content.decode()

    def test_any_link_redirects_alike(self, ws: Invited) -> None:
        response = Client().get("/invite/not-a-token/")

        assert (response.status_code, response["Location"]) == (302, PAGE)

    def test_only_get(self, ws: Invited) -> None:
        assert Client().post(f"/invite/{ws.token}/").status_code == 405


@pytest.mark.integration
class TestUnusable:
    """One page for every dead link: it names neither the workspace nor
    the email, so it tells nobody whether either exists."""

    def test_wrong_expired_revoked_used_and_replaced_look_the_same(self, ws: Invited) -> None:
        cards = [_card(Client().get(PAGE))]  # nothing in the session
        wrong = Client()
        wrong.get("/invite/not-a-token/")
        cards.append(_card(wrong.get(PAGE)))
        expire(ws.invitation)
        cards.append(_card(_opened(ws).get(PAGE)))
        for status in ("revoked", "accepted"):
            set_fields(ws.invitation, status=status)
            cards.append(_card(_opened(ws).get(PAGE)))

        assert len(set(cards)) == 1
        assert DEAD in cards[0]
        assert _workspace_name(ws) not in cards[0] and "example.com" not in cards[0]
        assert "Go to sign in" in cards[0]

    def test_forgets_the_dead_token(self, ws: Invited) -> None:
        expire(ws.invitation)
        client = _opened(ws)

        client.get(PAGE)

        assert SESSION_KEY not in client.session

    def test_a_signed_in_person_goes_back_to_their_boards(self, ws: Invited) -> None:
        response = _signed_in(a_user()).get(PAGE)

        assert DEAD in _card(response)
        # K183: the app's home, not the site.
        assert re.search(r'<a href="/boards/" [^>]*>Go to my boards</a>', _card(response))


@pytest.mark.integration
class TestSignUp:
    def test_shows_the_workspace_and_the_email_locked(self, ws: Invited) -> None:
        card = _card(_opened(ws).get(PAGE))

        assert f"Join {_workspace_name(ws)}" in card
        assert "Olga invited you as a member. Create your account to join." in card
        assert f'id="invite-email" type="email" value="{INVITED}" readonly' in card
        assert 'name="email"' not in card
        assert "Create account and join" in card

    def test_makes_the_account_signs_in_and_joins(self, ws: Invited) -> None:
        client = _opened(ws)

        response = client.post(PAGE, {"name": "Ana Lima", "password": PASSWORD})

        assert (response.status_code, response["Location"]) == (302, "/boards/")
        [ana] = User.objects.filter(email=INVITED)
        assert (ana.first_name, membership_of(ana)) == ("Ana Lima", (ws.id, "member"))
        assert status_of(ws.invitation) == "accepted"
        assert int(client.session["_auth_user_id"]) == ana.pk
        assert SESSION_KEY not in client.session
        home = client.get("/boards/", follow=True)
        assert f"You joined {_workspace_name(ws)}." in home.content.decode()
        # No personal workspace was made on the way in.
        assert membership_of(ana) == (ws.id, "member")

    @pytest.mark.parametrize(("headers", "sent"), [({}, True), ({"Sec-GPC": "1"}, False)])
    def test_sends_the_accepting_browsers_device(
        self, ws: Invited, settings: Any, headers: dict[str, str], sent: bool
    ) -> None:
        # K208: signup_completed, `invite`, with the device cookie unless
        # the browser opted out.
        analytics_on(settings)
        device_id = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"
        client = Client(headers=headers)
        client.cookies[DEVICE_COOKIE] = device_id

        _opened(ws, client).post(PAGE, {"name": "Ana", "password": PASSWORD})

        [event] = recorded(SIGNUP_COMPLETED)
        assert event["event_properties"]["signup_method"] == "invite"
        assert event.get("device_id") == (device_id if sent else None)

    def test_an_owner_invitation_makes_an_owner(self, ws: Invited) -> None:
        set_fields(ws.invitation, role=Role.OWNER)
        client = _opened(ws)

        client.post(PAGE, {"name": "Ana", "password": PASSWORD})

        [ana] = User.objects.filter(email=INVITED)
        assert membership_of(ana) == (ws.id, "owner")

    @pytest.mark.parametrize(
        ("data", "error"),
        [
            ({"name": "", "password": PASSWORD}, "This field is required."),
            ({"name": "Ana", "password": "123"}, "This password is too short."),
            ({"name": "Ana", "password": LIKE_THE_EMAIL}, "too similar to the email"),
        ],
    )
    def test_an_invalid_form_makes_nothing(
        self, ws: Invited, data: dict[str, str], error: str
    ) -> None:
        response = _opened(ws).post(PAGE, data)

        assert response.status_code == 200
        assert error in _card(response)
        assert 'aria-invalid="true"' in _card(response)
        assert (User.objects.filter(email=INVITED).count(), status_of(ws.invitation)) == (
            0,
            "pending",
        )

    def test_needs_a_csrf_token(self, ws: Invited) -> None:
        client = _opened(ws, Client(enforce_csrf_checks=True))

        response = client.post(PAGE, {"name": "Ana", "password": PASSWORD})

        assert response.status_code == 403
        assert User.objects.filter(email=INVITED).count() == 0

    def test_replay_makes_one_account(self, ws: Invited) -> None:
        """Two tabs of the same visitor: the second gets the dead page."""
        first, second = _opened(ws), _opened(ws)
        first.post(PAGE, {"name": "Ana", "password": PASSWORD})

        response = second.post(PAGE, {"name": "Ana", "password": PASSWORD})

        assert DEAD in _card(response)
        assert User.objects.filter(email=INVITED).count() == 1
        assert len(ws.accepted()) == 1


@pytest.mark.integration
class TestSignIn:
    def test_an_email_with_an_account_signs_in_and_comes_back(self, ws: Invited) -> None:
        ana = a_user()
        ana.set_password(PASSWORD)
        ana.save()
        client = _opened(ws)

        card = _card(client.get(PAGE))
        login = client.post(
            f"/login/?next={PAGE}", {"email": INVITED, "password": PASSWORD, "next": PAGE}
        )
        join = client.get(login["Location"])

        assert "Sign in as ana@example.com to join." in card
        assert f'href="/login/?next={PAGE}"' in card
        assert login["Location"] == PAGE
        assert "Join workspace" in _card(join)

    def test_making_an_account_for_it_goes_back_to_sign_in(self, ws: Invited) -> None:
        a_user()

        response = _opened(ws).post(PAGE, {"name": "Ana", "password": PASSWORD})

        assert response["Location"] == PAGE
        assert (User.objects.filter(email=INVITED).count(), status_of(ws.invitation)) == (
            1,
            "pending",
        )


@pytest.mark.integration
class TestSignedIn:
    def test_without_a_workspace_joins_in_one_click(self, ws: Invited) -> None:
        ana = a_user()
        client = _opened(ws, _signed_in(ana))

        card = _card(client.get(PAGE))
        response = client.post(PAGE)

        assert "Signed in as ana@example.com." in card and "will be removed" not in card
        assert (response.status_code, response["Location"]) == (302, "/boards/")
        assert membership_of(ana) == (ws.id, "member")
        assert SESSION_KEY not in client.session

    def test_an_empty_workspace_of_their_own_is_removed(self, ws: Invited) -> None:
        ana = a_user()
        empty = own_workspace(ana)
        client = _opened(ws, _signed_in(ana))

        card = _card(client.get(PAGE))
        client.post(PAGE)

        assert (
            "Your current workspace, Ana&#x27;s workspace, is empty, so it will be removed." in card
        )
        assert membership_of(ana) == (ws.id, "member")
        assert workspace_exists(empty.pk) is False

    def test_a_workspace_with_boards_refuses_and_says_why(self, ws: Invited) -> None:
        ana = a_user()
        mine = own_workspace(ana, boards=1)
        client = _opened(ws, _signed_in(ana))

        card = _card(client.get(PAGE))
        response = client.post(PAGE)

        assert "You already have a workspace" in card
        assert "which has boards or other people" in card
        assert "Ask Olga to invite another email address." in card
        assert "<form" not in card
        assert response["Location"] == PAGE
        assert (membership_of(ana), status_of(ws.invitation)) == ((mine.pk, "owner"), "pending")

    def test_another_account_is_asked_to_switch(self, ws: Invited) -> None:
        bia = a_user(email="bia@example.com", first_name="Bia")
        client = _opened(ws, _signed_in(bia))

        card = _card(client.get(PAGE))
        refused = client.post(PAGE)

        assert (
            "You are signed in as bia@example.com. This invite was sent to a•••@example.com."
            in card
        )
        assert INVITED not in card
        assert f'action="{SWITCH}"' in card
        assert refused["Location"] == PAGE
        assert (membership_of(bia), status_of(ws.invitation)) == (None, "pending")

    def test_switching_signs_out_and_keeps_the_invitation(self, ws: Invited) -> None:
        bia = a_user(email="bia@example.com", first_name="Bia")
        client = _opened(ws, _signed_in(bia))

        response = client.post(SWITCH)

        assert response["Location"] == f"/login/?next={PAGE}"
        assert "_auth_user_id" not in client.session
        assert client.session[SESSION_KEY] == ws.token

    def test_a_member_already_is_told_so(self, ws: Invited) -> None:
        mia = ws.member_membership.user
        mia.email = INVITED
        mia.save()

        card = _card(_opened(ws, _signed_in(mia)).get(PAGE))

        assert "You are already in" in card

    def test_replay_joins_once(self, ws: Invited) -> None:
        """A double click, or two tabs: the second finds the link used."""
        ana = a_user()
        first = _opened(ws, _signed_in(ana))
        second = _opened(ws, _signed_in(ana))
        first.post(PAGE)

        response = second.post(PAGE)

        assert DEAD in _card(response)
        assert membership_of(ana) == (ws.id, "member")
        assert len(ws.accepted()) == 1

    def test_needs_a_csrf_token(self, ws: Invited) -> None:
        ana = a_user()
        client = Client(enforce_csrf_checks=True)
        client.force_login(ana)
        _opened(ws, client)

        assert client.post(PAGE).status_code == 403
        assert client.post(SWITCH).status_code == 403
        assert membership_of(ana) is None

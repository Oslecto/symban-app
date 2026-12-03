"""The public sign-up pages (K166.2): the email form, "Check your email",
the emailed link and the name-and-password page behind it."""

import re
from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.core.cache import caches
from django.test import Client
from django.urls import reverse
from django.utils.timezone import now
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.analytics._outbox_helpers import analytics_on, recorded
from apps.analytics.domain.events import SIGNUP_COMPLETED
from apps.boards._page_helpers import board_page
from apps.boards.usecases import list_boards
from apps.integrations.domain.exceptions import SpamCheckFailed, SpamCheckUnavailable
from apps.integrations.gateways import captcha_gateway
from apps.workspaces._accept_helpers import INVITED, Invited, a_user, membership_of, status_of
from apps.workspaces._invitations_helpers import set_fields as set_invitation
from apps.workspaces._signup_helpers import (
    EMAIL,
    PASSWORD,
    a_pending_signup,
    all_signups,
    expire,
    open_signup_settings,
    reload,
    set_fields,
    signup_jobs,
    token_of,
)
from apps.workspaces.gateways import signup_gateway
from apps.workspaces.models import Membership, PendingSignup
from apps.workspaces.usecases import complete_signup
from core.page_views import DEVICE_COOKIE

START = "/signup/"
SENT = "/signup/sent/"
FINISH = "/signup/finish/"
SESSION_KEY = "workspaces.signup_token"
DEAD = "This link no longer works"
GONE = "This invite no longer works. You can start your own workspace."
DEVICE_ID = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"


@pytest.fixture(autouse=True)
def _signup_on(db: None, settings: Any) -> Iterator[None]:
    open_signup_settings(settings)
    settings.INVITATIONS_ENABLED = True
    caches["ratelimit"].clear()
    yield
    caches["ratelimit"].clear()


@pytest.fixture
def captcha() -> Iterator[mock.Mock]:
    """Cloudflare's siteverify is a third party: faked at its gateway
    (CLAUDE.md, "Mock policy"); it passes unless a test says otherwise."""
    with mock.patch.object(captcha_gateway, "verify", autospec=True) as verify:
        yield verify


def _card(response: Any) -> str:
    """The page's card, where every screen's text is. Any: a test response."""
    html: str = response.content.decode()
    match = re.search(r'<section [^>]*aria-labelledby="page-title".*?</section>', html, re.S)
    assert match is not None
    return match.group(0)


def _opened(pending: PendingSignup, client: Client | None = None) -> Client:
    """A client that followed the emailed link."""
    client = client or Client()
    client.get(f"/signup/{token_of(pending)}/")
    return client


def _accounts(email: str = EMAIL) -> list[User]:
    return list(User.objects.filter(email__iexact=email))


@pytest.mark.integration
class TestOff:
    def test_every_url_is_not_found_and_nothing_is_made(
        self, settings: Any, captcha: mock.Mock
    ) -> None:
        pending = a_pending_signup()
        client = _opened(pending)
        settings.SIGNUP_ENABLED = False

        responses = [
            Client().get(START),
            Client().post(START, {"email": EMAIL}),
            Client().get(SENT),
            Client().get(f"/signup/{token_of(pending)}/"),
            client.get(FINISH),
            client.post(FINISH, {"name": "Ana", "password": PASSWORD}),
        ]

        assert [r.status_code for r in responses] == [404] * 6
        assert (len(all_signups()), _accounts(), reload(pending).used_at) == (1, [], None)
        captcha.assert_not_called()

    def test_without_the_turnstile_keys_it_is_off(self, settings: Any) -> None:
        settings.TURNSTILE_SECRET_KEY = ""

        assert Client().get(START).status_code == 404

    def test_login_has_no_create_account_link(self, settings: Any) -> None:
        settings.SIGNUP_ENABLED = False

        page = Client().get("/login/").content.decode()

        assert "Create account" not in page and START not in page


@pytest.mark.integration
class TestLogin:
    def test_offers_create_account(self) -> None:
        page = Client().get("/login/").content.decode()

        assert "New to Symban?" in page
        assert f'href="{START}"' in page


@pytest.mark.integration
class TestStart:
    def test_shows_the_email_form_and_turnstile(self) -> None:
        response = Client().get(START)

        card = _card(response)
        assert response.status_code == 200
        assert "Create your account" in card
        assert 'name="email"' in card and 'autocomplete="email"' in card
        assert 'class="cf-turnstile' in card and 'data-action="signup"' in card
        assert 'data-sitekey="1x00000000000000000000AA"' in card
        assert "Email me a link" in card
        assert f'href="{reverse("core:login")}"' in card
        assert "challenges.cloudflare.com/turnstile" in response.content.decode()

    def test_says_creating_an_account_agrees_to_the_terms_and_the_privacy_policy(self) -> None:
        # K245: the line under the form, with a link to each page.
        card = _card(Client().get(START))

        notice = re.search(r"<p [^>]*>\s*By creating an account.*?</p>", card, re.S)
        assert notice is not None
        assert " ".join(re.sub(r"<[^>]+>", "", notice.group(0)).split()) == (
            "By creating an account you agree to the Terms and the Privacy Policy."
        )
        assert re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', notice.group(0)) == [
            ("/terms/", "Terms"),
            ("/privacy/", "Privacy Policy"),
        ]

    def test_sends_the_link_and_shows_check_your_email(
        self,
        captcha: mock.Mock,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        client = Client(REMOTE_ADDR="203.0.113.7")

        with django_capture_on_commit_callbacks() as callbacks:
            response = client.post(
                START,
                {"email": " Ana@Example.com ", "cf-turnstile-response": "cf-token"},
            )

        assert (response.status_code, response["Location"]) == (302, SENT)
        captcha.assert_called_once_with("cf-token", "203.0.113.7", "testserver", action="signup")
        assert [p.email for p in all_signups()] == [EMAIL]
        assert signup_jobs(callbacks) == 1
        sent = _card(client.get(SENT))
        assert "Check your email" in sent
        assert "<strong" in sent and EMAIL in sent
        assert "expires in 24 hours" in sent

    def test_an_address_with_an_account_gets_the_same_page(self, captcha: mock.Mock) -> None:
        a_user(EMAIL)
        with_account, without = Client(), Client()

        with_account.post(START, {"email": EMAIL})
        without.post(START, {"email": "bea@example.com"})

        assert _card(with_account.get(SENT)).replace(EMAIL, "X") == _card(
            without.get(SENT)
        ).replace("bea@example.com", "X")

    def test_over_the_limit_the_page_is_the_same(self, captcha: mock.Mock) -> None:
        client = Client()
        for _ in range(4):
            response = client.post(START, {"email": EMAIL})

        assert (response.status_code, response["Location"]) == (302, SENT)
        assert len(all_signups()) == 3

    @pytest.mark.parametrize(
        ("email", "error"),
        [("", "This field is required."), ("not-an-email", "Enter a valid email address.")],
    )
    def test_an_invalid_email_sends_nothing(
        self, captcha: mock.Mock, email: str, error: str
    ) -> None:
        response = Client().post(START, {"email": email})

        card = _card(response)
        assert response.status_code == 200
        assert error in card and 'aria-invalid="true"' in card
        assert all_signups() == []
        captcha.assert_not_called()

    def test_a_failed_bot_check_keeps_the_email(self, captcha: mock.Mock) -> None:
        captcha.side_effect = SpamCheckFailed()

        response = Client().post(START, {"email": EMAIL})

        card = _card(response)
        assert response.status_code == 200
        assert "We could not tell you are not a bot." in card
        assert 'aria-describedby="captcha-error"' in card
        assert f'value="{EMAIL}"' in card
        assert all_signups() == []

    def test_turnstile_down_says_try_again(self, captcha: mock.Mock) -> None:
        captcha.side_effect = SpamCheckUnavailable()

        response = Client().post(START, {"email": EMAIL})

        card = _card(response)
        assert response.status_code == 200
        assert 'role="alert"' in card and "Try again in a minute." in card
        assert all_signups() == []

    def test_needs_a_csrf_token(self, captcha: mock.Mock) -> None:
        response = Client(enforce_csrf_checks=True).post(START, {"email": EMAIL})

        assert response.status_code == 403
        assert all_signups() == []

    def test_a_signed_in_person_goes_to_their_boards(self) -> None:
        client = Client()
        client.force_login(a_user("bea@example.com"))

        assert client.get(START)["Location"] == "/boards/"
        assert client.get(SENT)["Location"] == "/boards/"


@pytest.mark.integration
class TestSent:
    def test_without_a_request_goes_back_to_the_form(self) -> None:
        response = Client().get(SENT)

        assert (response.status_code, response["Location"]) == (302, START)

    def test_send_again_prefills_the_address(self, captcha: mock.Mock) -> None:
        client = Client()
        client.post(START, {"email": EMAIL})

        card = _card(client.get(SENT))
        again = _card(client.get(START))

        assert f'href="{START}"' in card and "send it again" in card
        assert f'value="{EMAIL}"' in again


@pytest.mark.integration
class TestTheLink:
    def test_is_where_the_email_points(self) -> None:
        assert reverse("workspaces:signup_link", args=["abc"]) == signup_gateway.LINK_PATH.format(
            token="abc"
        )

    def test_moves_the_token_to_the_session_and_off_the_url(self) -> None:
        pending = a_pending_signup()
        client = Client()

        response = client.get(f"/signup/{token_of(pending)}/")

        assert (response.status_code, response["Location"]) == (302, FINISH)
        assert client.session[SESSION_KEY] == token_of(pending)
        assert token_of(pending) not in client.get(FINISH).content.decode()

    def test_only_get(self) -> None:
        assert Client().post(f"/signup/{token_of(a_pending_signup())}/").status_code == 405


@pytest.mark.integration
class TestUnusable:
    """One page for every dead link: it says nothing about the address."""

    def test_wrong_expired_and_used_look_the_same(self) -> None:
        cards = [_card(Client().get(FINISH))]  # nothing in the session
        wrong = Client()
        wrong.get("/signup/not-a-token/")
        cards.append(_card(wrong.get(FINISH)))
        expired = a_pending_signup()
        expire(expired)
        cards.append(_card(_opened(expired).get(FINISH)))
        used = a_pending_signup("bea@example.com")
        client = _opened(used)
        set_fields(used, used_at=used.created_at)
        cards.append(_card(client.get(FINISH)))

        assert len(set(cards)) == 1
        assert DEAD in cards[0] and "example.com" not in cards[0]
        assert f'href="{START}"' in cards[0]

    def test_forgets_the_dead_token(self) -> None:
        pending = a_pending_signup()
        expire(pending)
        client = _opened(pending)

        client.get(FINISH)

        assert SESSION_KEY not in client.session


@pytest.mark.integration
class TestFinish:
    def test_shows_the_confirmed_email_locked(self) -> None:
        card = _card(_opened(a_pending_signup()).get(FINISH))

        assert "Almost there" in card
        assert f'value="{EMAIL}" readonly' in card
        assert 'name="email"' not in card
        assert 'name="name"' in card and 'autocomplete="new-password"' in card
        assert ">Create account</button>" in card
        assert "invited" not in card

    def test_makes_the_account_and_its_workspace_and_signs_in(self) -> None:
        pending = a_pending_signup()
        client = _opened(pending)

        response = client.post(FINISH, {"name": "Ana Lima", "password": PASSWORD})

        assert (response.status_code, response["Location"]) == (302, "/boards/")
        [ana] = _accounts()
        assert ana.first_name == "Ana Lima"
        assert Membership.objects.get(user=ana).role == "owner"
        assert int(client.session["_auth_user_id"]) == ana.pk
        assert SESSION_KEY not in client.session
        assert reload(pending).used_at is not None
        # The new workspace has no board: it starts the welcome (K189.3).
        assert client.get("/boards/")["Location"] == "/boards/welcome/"

    @pytest.mark.parametrize(
        ("data", "error"),
        [
            ({"name": "", "password": PASSWORD}, "This field is required."),
            ({"name": "Ana", "password": "123"}, "This password is too short."),
        ],
    )
    def test_an_invalid_form_makes_nothing(self, data: dict[str, str], error: str) -> None:
        pending = a_pending_signup()

        response = _opened(pending).post(FINISH, data)

        assert response.status_code == 200
        assert error in _card(response) and 'aria-invalid="true"' in _card(response)
        assert (_accounts(), reload(pending).used_at) == ([], None)

    def test_replay_makes_one_account(self) -> None:
        pending = a_pending_signup()
        first, second = _opened(pending), _opened(pending)

        first.post(FINISH, {"name": "Ana", "password": PASSWORD})
        response = second.post(FINISH, {"name": "Ana", "password": PASSWORD})

        assert DEAD in _card(response)
        assert len(_accounts()) == 1
        assert "_auth_user_id" not in second.session

    def test_an_address_that_got_an_account_since_says_sign_in(self) -> None:
        client = _opened(a_pending_signup())
        a_user(EMAIL)

        cards = [_card(client.get(FINISH))]
        client = _opened(a_pending_signup())
        cards.append(_card(client.post(FINISH, {"name": "Ana", "password": PASSWORD})))

        for card in cards:
            assert "You already have an account" in card
            assert f'href="{reverse("core:login")}"' in card
        assert len(_accounts()) == 1

    def test_needs_a_csrf_token(self) -> None:
        client = _opened(a_pending_signup(), Client(enforce_csrf_checks=True))

        response = client.post(FINISH, {"name": "Ana", "password": PASSWORD})

        assert response.status_code == 403
        assert _accounts() == []

    def test_a_signed_in_person_goes_to_their_boards(self) -> None:
        client = _opened(a_pending_signup())
        client.force_login(a_user("bea@example.com"))

        assert client.get(FINISH)["Location"] == "/boards/"
        assert client.post(FINISH, {"name": "Ana", "password": PASSWORD})["Location"] == "/boards/"
        assert _accounts() == []


@pytest.mark.integration
class TestInvited:
    """A pending invitation to the address: join it or start a workspace."""

    def test_offers_to_join_or_start_a_workspace(self) -> None:
        ws = Invited()

        card = _card(_opened(a_pending_signup(INVITED)).get(FINISH))

        name = ws.invitation.workspace.name
        assert f"You were invited to {name}" in card
        assert "Olga invited you as a member." in card
        assert f'name="invitation" value="{ws.invitation.pk}"' in card and f"Join {name}" in card
        assert 'name="invitation" value=""' in card and "Start my own workspace" in card

    def test_join_enters_the_team(self) -> None:
        ws = Invited()
        client = _opened(a_pending_signup(INVITED))

        response = client.post(
            FINISH, {"name": "Ana", "password": PASSWORD, "invitation": ws.invitation.pk}
        )

        assert (response.status_code, response["Location"]) == (302, "/boards/")
        [ana] = _accounts(INVITED)
        assert membership_of(ana) == (ws.id, "member")
        assert status_of(ws.invitation) == "accepted"
        home = client.get("/boards/", follow=True).content.decode()
        assert f"You joined {ws.invitation.workspace.name}." in home

    def test_join_lands_on_the_team_board(self) -> None:
        # K189.3: the welcome is for an empty workspace; the team's has boards.
        ws = Invited()
        client = _opened(a_pending_signup(INVITED))

        client.post(FINISH, {"name": "Ana", "password": PASSWORD, "invitation": ws.invitation.pk})

        team_boards = [
            f"{board_page(board.id)}" for board in list_boards.execute(ws.id, within=None)
        ]
        assert team_boards and client.get("/boards/")["Location"] in team_boards

    def test_start_my_own_workspace_leaves_the_invitation(self) -> None:
        ws = Invited()
        client = _opened(a_pending_signup(INVITED))

        client.post(FINISH, {"name": "Ana", "password": PASSWORD, "invitation": ""})

        [ana] = _accounts(INVITED)
        assert membership_of(ana) not in (None, (ws.id, "member"))
        assert status_of(ws.invitation) == "pending"
        assert "You joined" not in client.get("/boards/", follow=True).content.decode()

    def test_another_invitation_id_is_refused(self) -> None:
        ws = Invited()
        client = _opened(a_pending_signup(INVITED))

        response = client.post(
            FINISH, {"name": "Ana", "password": PASSWORD, "invitation": ws.invitation.pk + 1}
        )

        assert response.status_code == 200
        assert GONE in _card(response)
        assert _accounts(INVITED) == []

    def test_an_invitation_revoked_since_the_page_shows_it_gone(self) -> None:
        ws = Invited()
        pending = a_pending_signup(INVITED)
        client = _opened(pending)
        client.get(FINISH)
        set_invitation(ws.invitation, status="revoked")

        response = client.post(
            FINISH, {"name": "Ana", "password": PASSWORD, "invitation": ws.invitation.pk}
        )

        card = _card(response)
        assert response.status_code == 200
        assert GONE in card and "You were invited" not in card
        assert 'value="Ana"' in card and ">Create account</button>" in card
        assert (_accounts(INVITED), reload(pending).used_at) == ([], None)

    def test_an_invitation_revoked_mid_request_keeps_the_link(self) -> None:
        """Revoked between the page's read and the account: the use case
        refuses, nothing is made, and the page shows again without it."""
        ws = Invited()
        pending = a_pending_signup(INVITED)
        client = _opened(pending)
        real = complete_signup.execute

        def revoked_first(*args: Any, **kwargs: Any) -> User:
            set_invitation(ws.invitation, status="revoked")
            return real(*args, **kwargs)

        with mock.patch.object(complete_signup, "execute", side_effect=revoked_first):
            response = client.post(
                FINISH, {"name": "Ana", "password": PASSWORD, "invitation": ws.invitation.pk}
            )

        assert (response.status_code, response["Location"]) == (302, FINISH)
        assert (_accounts(INVITED), reload(pending).used_at) == ([], None)
        page = client.get(FINISH)
        assert GONE in page.content.decode()
        assert "You were invited" not in _card(page)


@pytest.mark.integration
class TestDeviceId:
    """K208: the visitor's device cookie reaches signup_completed, kept on
    the sign-up row from the email step (the link may open elsewhere), else
    from the browser that finishes; never after Sec-GPC or DNT."""

    @pytest.fixture(autouse=True)
    def _analytics_on(self, settings: Any) -> None:
        analytics_on(settings)

    def _ask(self, cookie: str = DEVICE_ID, **headers: str) -> int:
        client = Client(headers=headers)
        client.cookies[DEVICE_COOKIE] = cookie
        response = client.post(START, {"email": EMAIL, "cf-turnstile-response": "cf-token"})
        return response.status_code

    def test_the_email_step_keeps_the_device(self, captcha: mock.Mock) -> None:
        self._ask()

        assert [p.device_id for p in all_signups()] == [DEVICE_ID]

    @pytest.mark.parametrize(
        "cookie",
        [f"urn:uuid:{DEVICE_ID}", f"{{{DEVICE_ID.upper()}}}"],
        ids=["urn", "braces upper case"],
    )
    def test_another_spelling_of_the_device_is_kept_canonical(
        self, captcha: mock.Mock, cookie: str
    ) -> None:
        status = self._ask(cookie)

        assert (status, [p.device_id for p in all_signups()]) == (302, [DEVICE_ID])

    def test_another_spelling_reaches_the_event_canonical(self) -> None:
        client = Client()
        client.cookies[DEVICE_COOKIE] = f"urn:uuid:{DEVICE_ID}"

        _opened(a_pending_signup(), client).post(FINISH, {"name": "Ana", "password": PASSWORD})

        [event] = recorded(SIGNUP_COMPLETED)
        assert event["device_id"] == DEVICE_ID

    @pytest.mark.parametrize("header", ["Sec-GPC", "DNT"])
    def test_an_opt_out_keeps_none(self, captcha: mock.Mock, header: str) -> None:
        self._ask(**{header: "1"})

        assert [p.device_id for p in all_signups()] == [""]

    def test_the_link_opened_elsewhere_sends_the_kept_device(self, captcha: mock.Mock) -> None:
        self._ask()
        [pending] = all_signups()
        set_fields(pending, sent_at=now())  # As the queued email job would.
        client = _opened(pending)

        client.post(FINISH, {"name": "Ana", "password": PASSWORD})

        [event] = recorded(SIGNUP_COMPLETED)
        assert event["device_id"] == DEVICE_ID

    def test_without_a_kept_device_the_finishing_browsers_is_sent(self) -> None:
        client = Client()
        client.cookies[DEVICE_COOKIE] = DEVICE_ID

        _opened(a_pending_signup(), client).post(FINISH, {"name": "Ana", "password": PASSWORD})

        [event] = recorded(SIGNUP_COMPLETED)
        assert event["device_id"] == DEVICE_ID

    def test_a_finishing_browser_that_opted_out_sends_none(self) -> None:
        client = Client(headers={"DNT": "1"})
        client.cookies[DEVICE_COOKIE] = DEVICE_ID

        _opened(a_pending_signup(), client).post(FINISH, {"name": "Ana", "password": PASSWORD})

        [event] = recorded(SIGNUP_COMPLETED)
        assert "device_id" not in event

from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth import authenticate
from django.contrib.auth.models import User

from apps.analytics._outbox_helpers import analytics_on, recorded
from apps.analytics.domain.events import SIGNUP_COMPLETED
from apps.lifecycle._onboarding_helpers import onboarding_events, onboarding_on
from apps.workspaces._accept_helpers import Invited, a_user, membership_of, status_of
from apps.workspaces._invitations_helpers import expire, set_fields
from apps.workspaces._signup_helpers import (
    EMAIL,
    PASSWORD,
    a_pending_signup,
    open_signup_settings,
    reload,
    token_of,
)
from apps.workspaces._signup_helpers import expire as expire_signup
from apps.workspaces.domain.exceptions import (
    AccountExists,
    InvitationUnusable,
    SignupClosed,
    SignupLinkUnusable,
)
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.usecases import complete_signup

DEVICE_ID = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"
OTHER_DEVICE_ID = "5f0e2a51-3c4b-4d7e-8f90-a1b2c3d4e5f6"


# The django-q broker: an outage there must not fail a sign-up (K326.5).
ONBOARDING_QUEUE = "apps.lifecycle.gateways.onboarding_event_gateway.async_task"


@pytest.fixture(autouse=True)
def _signup_on(db: None, settings: Any) -> None:
    open_signup_settings(settings)
    settings.INVITATIONS_ENABLED = True
    analytics_on(settings)


def _signups_completed() -> list[dict[str, Any]]:
    """K208: the signup_completed payloads, without the parts that change
    per run (time, insert_id)."""
    keep = ("user_id", "device_id", "groups", "event_properties")
    return [{k: p[k] for k in keep if k in p} for p in recorded(SIGNUP_COMPLETED)]


def _accounts() -> list[User]:
    return list(User.objects.filter(email__iexact=EMAIL))


@pytest.mark.integration
class TestCompleteSignup:
    def test_makes_the_account_and_its_own_workspace(self) -> None:
        pending = a_pending_signup()

        user = complete_signup.execute(token_of(pending), "Ana Lima", PASSWORD, None)

        [ana] = _accounts()
        assert (ana.pk, ana.username, ana.email, ana.first_name) == (
            user.pk,
            EMAIL,
            EMAIL,
            "Ana Lima",
        )
        assert authenticate(None, email=EMAIL, password=PASSWORD) == ana
        membership = membership_of(ana)
        assert membership is not None and membership[1] == "owner"
        assert Workspace.objects.get(pk=membership[0]).name == "Ana Lima's workspace"
        assert reload(pending).used_at is not None

    def test_joins_the_invitation_chosen_instead(self) -> None:
        ws = Invited()
        pending = a_pending_signup()
        workspaces_before = Workspace.objects.count()

        user = complete_signup.execute(token_of(pending), "Ana", PASSWORD, ws.invitation.pk)

        assert membership_of(user) == (ws.id, "member")
        assert status_of(ws.invitation) == "accepted"
        assert Workspace.objects.count() == workspaces_before
        [payload] = ws.accepted()
        assert payload["actor"] == {"kind": "person", "id": user.pk, "name": "Ana"}

    def test_a_long_email_gets_a_username_named_after_the_row(self) -> None:
        email = "a" * 140 + "@example.com"
        pending = a_pending_signup(email)

        user = complete_signup.execute(token_of(pending), "Ana", PASSWORD, None)

        assert (user.username, user.email) == (f"signup-{pending.pk}", email)

    def test_replay_makes_no_second_account(self) -> None:
        token = token_of(a_pending_signup())
        complete_signup.execute(token, "Ana", PASSWORD, None)

        with pytest.raises(SignupLinkUnusable):
            complete_signup.execute(token, "Ana", PASSWORD, None)

        assert len(_accounts()) == 1
        assert Membership.objects.count() == 1

    @pytest.mark.parametrize("state", ["wrong", "expired", "unsent"])
    def test_a_link_that_cannot_be_used_makes_nothing(self, state: str) -> None:
        pending = a_pending_signup(sent=state != "unsent")
        token = token_of(pending)
        if state == "wrong":
            token = token[:-2] + "xx"
        elif state == "expired":
            expire_signup(pending)

        with pytest.raises(SignupLinkUnusable):
            complete_signup.execute(token, "Ana", PASSWORD, None)

        assert (_accounts(), Workspace.objects.count()) == ([], 0)

    def test_an_address_with_an_account_leaves_the_link_and_makes_nothing(self) -> None:
        pending = a_pending_signup()
        a_user(email="Ana@Example.com")

        with pytest.raises(AccountExists):
            complete_signup.execute(token_of(pending), "Ana", PASSWORD, None)

        assert len(_accounts()) == 1
        assert reload(pending).used_at is None

    @pytest.mark.parametrize("state", ["expired", "revoked", "accepted", "other address", "off"])
    def test_an_invitation_that_cannot_be_joined_rolls_everything_back(
        self, state: str, settings: Any
    ) -> None:
        ws = Invited()
        if state == "expired":
            expire(ws.invitation)
        elif state == "other address":
            set_fields(ws.invitation, email="bia@example.com")
        elif state == "off":
            settings.INVITATIONS_ENABLED = False
        else:
            set_fields(ws.invitation, status=state)
        pending = a_pending_signup()

        with pytest.raises(InvitationUnusable):
            complete_signup.execute(token_of(pending), "Ana", PASSWORD, ws.invitation.pk)

        assert _accounts() == []
        assert reload(pending).used_at is None
        assert ws.accepted() == []

    def test_refused_while_switched_off(self, settings: Any) -> None:
        pending = a_pending_signup()
        settings.SIGNUP_ENABLED = False

        with pytest.raises(SignupClosed):
            complete_signup.execute(token_of(pending), "Ana", PASSWORD, None)

        assert _accounts() == []


@pytest.mark.integration
class TestSignupCompletedEvent:
    """K208: the account and its signup_completed commit together, once."""

    def test_a_new_workspace_is_public_and_owned_with_the_stored_device(self) -> None:
        pending = a_pending_signup(device_id=DEVICE_ID)

        user = complete_signup.execute(
            token_of(pending), "Ana", PASSWORD, None, device_id=OTHER_DEVICE_ID
        )

        membership = membership_of(user)
        assert membership is not None
        assert _signups_completed() == [
            {
                "user_id": str(user.pk),
                "device_id": DEVICE_ID,
                "groups": {"workspace": str(membership[0])},
                "event_properties": {
                    "signup_method": "public",
                    "is_workspace_owner": True,
                    "workspace_id": membership[0],
                    "workspace_name": "Ana's workspace",
                },
            }
        ]

    def test_joining_an_invitation_is_public_and_not_owned(self) -> None:
        ws = Invited()
        pending = a_pending_signup()

        user = complete_signup.execute(token_of(pending), "Ana", PASSWORD, ws.invitation.pk)

        assert _signups_completed() == [
            {
                "user_id": str(user.pk),
                "groups": {"workspace": str(ws.id)},
                "event_properties": {
                    "signup_method": "public",
                    "is_workspace_owner": False,
                    "workspace_id": ws.id,
                    "workspace_name": Workspace.objects.get(pk=ws.id).name,
                },
            }
        ]

    def test_without_a_stored_device_the_finishing_browsers_one_is_sent(self) -> None:
        pending = a_pending_signup()

        complete_signup.execute(token_of(pending), "Ana", PASSWORD, None, device_id=DEVICE_ID)

        [event] = _signups_completed()
        assert event["device_id"] == DEVICE_ID

    def test_replay_records_one_event(self) -> None:
        token = token_of(a_pending_signup(device_id=DEVICE_ID))
        complete_signup.execute(token, "Ana", PASSWORD, None)

        with pytest.raises(SignupLinkUnusable):
            complete_signup.execute(token, "Ana", PASSWORD, None)

        assert (len(_accounts()), len(_signups_completed())) == (1, 1)

    def test_a_refusal_after_the_account_records_nothing(self) -> None:
        ws = Invited()
        set_fields(ws.invitation, status="revoked")
        pending = a_pending_signup(device_id=DEVICE_ID)

        with pytest.raises(InvitationUnusable):
            complete_signup.execute(token_of(pending), "Ana", PASSWORD, ws.invitation.pk)

        assert (_accounts(), _signups_completed()) == ([], [])

    def test_an_address_with_an_account_records_nothing(self) -> None:
        pending = a_pending_signup()
        a_user(email="Ana@Example.com")

        with pytest.raises(AccountExists):
            complete_signup.execute(token_of(pending), "Ana", PASSWORD, None)

        assert _signups_completed() == []


@pytest.mark.integration
class TestSignupEvent:
    """K326.5: one `signup` onboarding event per external sign-up, recorded
    with the account (it replaces K321's notice)."""

    def test_a_new_workspace_records_one_public_event(self, settings: Any) -> None:
        onboarding_on(settings)

        user = complete_signup.execute(token_of(a_pending_signup()), "Ana", PASSWORD, None)

        membership = membership_of(user)
        assert membership is not None
        [(kind, person, workspace, method, _, status)] = onboarding_events()
        assert (kind, person, workspace, method, status) == (
            "signup",
            user.pk,
            membership[0],
            "public",
            "pending",
        )

    def test_joining_an_invitation_records_its_workspace(self, settings: Any) -> None:
        onboarding_on(settings)
        ws = Invited()

        user = complete_signup.execute(
            token_of(a_pending_signup()), "Ana", PASSWORD, ws.invitation.pk
        )

        [(kind, person, workspace, method, _, _)] = onboarding_events()
        assert (kind, person, workspace, method) == ("signup", user.pk, ws.id, "public")

    def test_joining_an_internal_owners_workspace_records_nothing(self, settings: Any) -> None:
        ws = Invited()
        onboarding_on(settings, internal=(ws.owner.id,))

        complete_signup.execute(token_of(a_pending_signup()), "Ana", PASSWORD, ws.invitation.pk)

        assert onboarding_events() == []

    def test_recorded_with_analytics_off(self, settings: Any) -> None:
        settings.AMPLITUDE_API_KEY = ""
        onboarding_on(settings)

        complete_signup.execute(token_of(a_pending_signup()), "Ana", PASSWORD, None)

        assert len(onboarding_events()) == 1
        assert _signups_completed() == []

    def test_a_refused_sign_up_records_nothing(self, settings: Any) -> None:
        onboarding_on(settings)
        ws = Invited()
        set_fields(ws.invitation, status="revoked")

        with pytest.raises(InvitationUnusable):
            complete_signup.execute(token_of(a_pending_signup()), "Ana", PASSWORD, ws.invitation.pk)

        assert onboarding_events() == []

    def test_replay_records_once(self, settings: Any) -> None:
        onboarding_on(settings)
        token = token_of(a_pending_signup())
        complete_signup.execute(token, "Ana", PASSWORD, None)

        with pytest.raises(SignupLinkUnusable):
            complete_signup.execute(token, "Ana", PASSWORD, None)

        assert len(onboarding_events()) == 1

    def test_without_the_emitter_nothing_is_recorded(self, settings: Any) -> None:
        settings.ONBOARDING_EVENTS_URL = ""

        complete_signup.execute(token_of(a_pending_signup()), "Ana", PASSWORD, None)

        assert onboarding_events() == []
        assert len(_accounts()) == 1


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
def test_a_broken_queue_never_fails_the_sign_up(settings: Any) -> None:
    """The job is queued on commit, robust: the account stays and the row
    stays pending for the sweep."""
    open_signup_settings(settings)
    onboarding_on(settings)

    with patch(ONBOARDING_QUEUE, side_effect=ConnectionError("broker down")):
        user = complete_signup.execute(token_of(a_pending_signup()), "Ana", PASSWORD, None)

    assert [account.pk for account in _accounts()] == [user.pk]
    assert [status for *_, status in onboarding_events()] == ["pending"]

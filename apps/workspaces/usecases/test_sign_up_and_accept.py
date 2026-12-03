from typing import Any

import pytest
from django.contrib.auth import authenticate
from django.contrib.auth.models import User

from apps.analytics._outbox_helpers import analytics_on, recorded
from apps.analytics.domain.events import SIGNUP_COMPLETED
from apps.lifecycle._onboarding_helpers import onboarding_events, onboarding_on
from apps.workspaces._accept_helpers import INVITED, Invited, a_user, membership_of, status_of
from apps.workspaces._invitations_helpers import set_fields
from apps.workspaces.domain.exceptions import AccountExists, InvitationUnusable
from apps.workspaces.gateways import membership_gateway
from apps.workspaces.usecases import sign_up_and_accept

PASSWORD = "a-long-passphrase-9"  # pragma: allowlist secret
DEVICE_ID = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"


@pytest.fixture
def ws(db: None) -> Invited:
    return Invited()


def _invited_users() -> list[User]:
    return list(User.objects.filter(email__iexact=INVITED))


@pytest.mark.integration
class TestSignUpAndAccept:
    def test_makes_the_account_and_joins(self, ws: Invited) -> None:
        user_id = sign_up_and_accept.execute(ws.token, "Ana Lima", PASSWORD).pk

        [ana] = _invited_users()
        assert (ana.pk, ana.username, ana.email, ana.first_name) == (
            user_id,
            INVITED,
            INVITED,
            "Ana Lima",
        )
        assert authenticate(None, email=INVITED, password=PASSWORD) == ana
        assert membership_of(ana) == (ws.id, "member")
        assert status_of(ws.invitation) == "accepted"
        [payload] = ws.accepted()
        assert payload["actor"] == {"kind": "person", "id": ana.pk, "name": "Ana Lima"}

    def test_a_long_email_gets_a_username_named_after_the_invitation(self, ws: Invited) -> None:
        email = "a" * 140 + "@example.com"
        set_fields(ws.invitation, email=email)

        user_id = sign_up_and_accept.execute(ws.token, "Ana", PASSWORD).pk

        assert User.objects.get(pk=user_id).username == f"invited-{ws.invitation.pk}"

    def test_an_email_with_an_account_signs_in_instead(self, ws: Invited) -> None:
        a_user(email="Ana@Example.com")

        with pytest.raises(AccountExists, match=r"Sign in to accept the invite\."):
            sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        assert (len(_invited_users()), status_of(ws.invitation)) == (1, "pending")

    def test_a_taken_username_is_an_account_that_exists(self, ws: Invited) -> None:
        User.objects.create(username=INVITED)

        with pytest.raises(AccountExists):
            sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        assert (_invited_users(), status_of(ws.invitation)) == ([], "pending")

    def test_an_unusable_link_makes_no_account(self, ws: Invited) -> None:
        set_fields(ws.invitation, status="revoked")

        with pytest.raises(InvitationUnusable):
            sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        assert _invited_users() == []

    def test_replay_makes_one_account(self, ws: Invited) -> None:
        sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        with pytest.raises(InvitationUnusable):
            sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        assert len(_invited_users()) == 1
        assert len(ws.accepted()) == 1


@pytest.mark.integration
class TestSignupCompletedEvent:
    """K208: the account and its signup_completed commit together, once."""

    @pytest.fixture(autouse=True)
    def _analytics_on(self, settings: Any) -> None:
        analytics_on(settings)

    def test_an_invited_account_is_invite_and_not_owned(self, ws: Invited) -> None:
        set_fields(ws.invitation, role="owner")

        user = sign_up_and_accept.execute(ws.token, "Ana", PASSWORD, device_id=DEVICE_ID)

        [payload] = recorded(SIGNUP_COMPLETED)
        assert (payload["user_id"], payload["device_id"], payload["event_properties"]) == (
            str(user.pk),
            DEVICE_ID,
            {
                "signup_method": "invite",
                "is_workspace_owner": False,
                "workspace_id": ws.id,
                "workspace_name": membership_gateway.workspace_name(ws.id),
            },
        )

    def test_without_a_device_none_is_sent(self, ws: Invited) -> None:
        sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        [payload] = recorded(SIGNUP_COMPLETED)
        assert "device_id" not in payload

    def test_replay_records_one_event(self, ws: Invited) -> None:
        sign_up_and_accept.execute(ws.token, "Ana", PASSWORD, device_id=DEVICE_ID)

        with pytest.raises(InvitationUnusable):
            sign_up_and_accept.execute(ws.token, "Ana", PASSWORD, device_id=DEVICE_ID)

        assert (len(_invited_users()), len(recorded(SIGNUP_COMPLETED))) == (1, 1)

    def test_an_email_with_an_account_records_nothing(self, ws: Invited) -> None:
        a_user(email="Ana@Example.com")

        with pytest.raises(AccountExists):
            sign_up_and_accept.execute(ws.token, "Ana", PASSWORD, device_id=DEVICE_ID)

        assert recorded(SIGNUP_COMPLETED) == []


@pytest.mark.integration
class TestSignupEvent:
    """K326.5: an invited sign-up records one `signup` event, as `invite`."""

    def test_an_invited_account_records_an_invite_event(self, ws: Invited, settings: Any) -> None:
        onboarding_on(settings)

        user = sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        [(kind, person, workspace, method, _, _)] = onboarding_events()
        assert (kind, person, workspace, method) == ("signup", user.pk, ws.id, "invite")

    def test_joining_an_internal_owners_workspace_records_nothing(
        self, ws: Invited, settings: Any
    ) -> None:
        onboarding_on(settings, internal=(ws.owner.id,))

        sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        assert onboarding_events() == []

    def test_replay_records_once(self, ws: Invited, settings: Any) -> None:
        onboarding_on(settings)
        sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        with pytest.raises(InvitationUnusable):
            sign_up_and_accept.execute(ws.token, "Ana", PASSWORD)

        assert len(onboarding_events()) == 1

from datetime import timedelta
from typing import Any

import pytest
from django.utils.timezone import now

from apps.workspaces._accept_helpers import Invited, a_user
from apps.workspaces._invitations_helpers import an_invitation, expire, set_fields
from apps.workspaces._signup_helpers import (
    EMAIL,
    a_pending_signup,
    open_signup_settings,
    token_of,
)
from apps.workspaces._signup_helpers import expire as expire_signup
from apps.workspaces._signup_helpers import set_fields as set_signup
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import AccountExists, SignupClosed, SignupLinkUnusable
from apps.workspaces.domain.signup import SignupInvitation, SignupPage
from apps.workspaces.factories import MembershipFactory, UserFactory, WorkspaceFactory
from apps.workspaces.usecases import open_signup


@pytest.fixture(autouse=True)
def _signup_on(db: None, settings: Any) -> None:
    open_signup_settings(settings)
    settings.INVITATIONS_ENABLED = True


@pytest.mark.integration
class TestOpenSignup:
    def test_shows_the_proven_address_with_no_invitation(self) -> None:
        pending = a_pending_signup()

        assert open_signup.execute(token_of(pending)) == SignupPage(email=EMAIL, invitation=None)

    def test_offers_the_newest_pending_invitation_to_that_address(self) -> None:
        older = Invited()
        set_fields(older.invitation, created_at=now() - timedelta(days=1))
        owner = UserFactory.create(first_name="Olga", last_name="Owner")
        MembershipFactory.create(
            user=owner, workspace=WorkspaceFactory.create(name="Acme Ops"), role="owner"
        )
        newer = an_invitation(owner.membership.workspace_id, owner.pk, EMAIL, Role.OWNER)

        page = open_signup.execute(token_of(a_pending_signup()))

        assert page == SignupPage(
            email=EMAIL,
            invitation=SignupInvitation(
                id=newer.pk, workspace_name="Acme Ops", invited_by="Olga Owner", role=Role.OWNER
            ),
        )

    def test_names_no_inviter_when_they_were_deleted(self) -> None:
        ws = Invited()
        set_fields(ws.invitation, invited_by=None)

        page = open_signup.execute(token_of(a_pending_signup()))

        assert page.invitation is not None
        assert (page.invitation.id, page.invitation.invited_by) == (ws.invitation.pk, None)

    @pytest.mark.parametrize("state", ["expired", "revoked", "accepted", "other address"])
    def test_ignores_an_invitation_that_cannot_be_joined(self, state: str) -> None:
        ws = Invited()
        if state == "expired":
            expire(ws.invitation)
        elif state == "other address":
            set_fields(ws.invitation, email="bia@example.com")
        else:
            set_fields(ws.invitation, status=state)

        assert open_signup.execute(token_of(a_pending_signup())).invitation is None

    def test_ignores_invitations_while_they_are_switched_off(self, settings: Any) -> None:
        Invited()
        settings.INVITATIONS_ENABLED = False

        assert open_signup.execute(token_of(a_pending_signup())).invitation is None

    @pytest.mark.parametrize("state", ["wrong", "expired", "used", "unsent"])
    def test_a_link_that_cannot_be_used_says_so_and_nothing_else(self, state: str) -> None:
        pending = a_pending_signup(sent=state != "unsent")
        token = token_of(pending)
        if state == "wrong":
            token = token[:-2] + "xx"
        elif state == "expired":
            expire_signup(pending)
        elif state == "used":
            set_signup(pending, used_at=now())

        with pytest.raises(SignupLinkUnusable):
            open_signup.execute(token)

    def test_an_address_that_got_an_account_meanwhile_signs_in(self) -> None:
        pending = a_pending_signup()
        a_user(email="Ana@Example.com")

        with pytest.raises(AccountExists):
            open_signup.execute(token_of(pending))

    def test_refused_while_switched_off(self, settings: Any) -> None:
        pending = a_pending_signup()
        settings.SIGNUP_ENABLED = False

        with pytest.raises(SignupClosed):
            open_signup.execute(token_of(pending))

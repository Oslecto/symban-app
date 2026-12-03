import pytest

from apps.workspaces._accept_helpers import (
    INVITED,
    Invited,
    a_user,
    membership_of,
    own_workspace,
    person_of,
)
from apps.workspaces._invitations_helpers import expire, set_fields
from apps.workspaces.domain.acceptance import AcceptScreen, InvitationPage
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import InvitationUnusable
from apps.workspaces.usecases import open_invitation, resend_invitation


@pytest.fixture
def ws(db: None) -> Invited:
    return Invited()


def _page(ws: Invited, screen: AcceptScreen, current: str | None = None) -> InvitationPage:
    return InvitationPage(
        screen=screen,
        workspace_name=ws.task.column.board.workspace.name,
        invited_by="Olga",
        email=INVITED,
        role=Role.MEMBER,
        current_workspace=current,
    )


@pytest.mark.integration
class TestVisitor:
    def test_without_an_account_creates_one(self, ws: Invited) -> None:
        assert open_invitation.execute(ws.token, None) == _page(ws, AcceptScreen.SIGN_UP)

    def test_with_an_account_signs_in(self, ws: Invited) -> None:
        a_user(email="ANA@example.com")

        assert open_invitation.execute(ws.token, None) == _page(ws, AcceptScreen.SIGN_IN)

    def test_names_the_role_and_no_inviter_once_they_are_gone(self, ws: Invited) -> None:
        set_fields(ws.invitation, role=Role.OWNER, invited_by=None)

        page = open_invitation.execute(ws.token, None)

        assert (page.role, page.invited_by) == (Role.OWNER, None)


@pytest.mark.integration
class TestSignedIn:
    def test_another_account_is_asked_to_switch(self, ws: Invited) -> None:
        bia = a_user(email="bia@example.com", first_name="Bia")
        own_workspace(bia)

        page = open_invitation.execute(ws.token, person_of(bia))

        assert page == _page(ws, AcceptScreen.WRONG_ACCOUNT, "Bia's workspace")
        assert page.masked_email == "a•••@example.com"

    def test_an_empty_workspace_of_their_own_is_left_behind(self, ws: Invited) -> None:
        ana = a_user()
        own_workspace(ana)

        page = open_invitation.execute(ws.token, person_of(ana))

        assert page == _page(ws, AcceptScreen.JOIN_LEAVING_EMPTY, "Ana's workspace")

    def test_a_workspace_with_boards_refuses(self, ws: Invited) -> None:
        ana = a_user()
        own_workspace(ana, boards=1)

        page = open_invitation.execute(ws.token, person_of(ana))

        assert page == _page(ws, AcceptScreen.REFUSED, "Ana's workspace")

    def test_a_workspace_with_other_people_refuses(self, ws: Invited) -> None:
        ana = a_user()
        own_workspace(ana, others=1)

        assert open_invitation.execute(ws.token, person_of(ana)).screen is AcceptScreen.REFUSED

    def test_a_member_already_is_told_so(self, ws: Invited) -> None:
        ana = a_user()
        ws_membership = ws.member_membership
        ws_membership.user = ana
        ws_membership.save()

        page = open_invitation.execute(ws.token, person_of(ana))

        assert page.screen is AcceptScreen.ALREADY_MEMBER

    def test_without_a_workspace_joins_and_none_is_made(self, ws: Invited) -> None:
        ana = a_user()

        page = open_invitation.execute(ws.token, person_of(ana))

        assert page == _page(ws, AcceptScreen.JOIN)
        assert membership_of(ana) is None


@pytest.mark.integration
class TestUnusable:
    def test_a_wrong_token(self, ws: Invited) -> None:
        with pytest.raises(InvitationUnusable, match=r"This invite no longer works\."):
            open_invitation.execute(ws.token + "x", None)

    def test_an_expired_invitation(self, ws: Invited) -> None:
        expire(ws.invitation)

        with pytest.raises(InvitationUnusable):
            open_invitation.execute(ws.token, None)

    @pytest.mark.parametrize("status", ["revoked", "accepted"])
    def test_a_revoked_or_used_invitation(self, ws: Invited, status: str) -> None:
        set_fields(ws.invitation, status=status)

        with pytest.raises(InvitationUnusable):
            open_invitation.execute(ws.token, None)

    def test_the_link_a_resend_replaced(self, ws: Invited) -> None:
        resend_invitation.execute(ws.id, ws.invitation.pk, actor=ws.owner)

        with pytest.raises(InvitationUnusable):
            open_invitation.execute(ws.token, None)

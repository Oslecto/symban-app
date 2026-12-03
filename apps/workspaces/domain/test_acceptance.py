import pytest

from apps.workspaces.domain.acceptance import (
    AcceptScreen,
    CurrentWorkspace,
    check_can_accept,
    mask_email,
    signed_in_screen,
    username_for,
    visitor_screen,
)
from apps.workspaces.domain.exceptions import (
    AlreadyMember,
    WorkspaceNotEmpty,
    WrongAccount,
)

INVITED = "ana@example.com"
TARGET = 7


def _current(*, boards: int = 0, members: int = 1, workspace_id: int = 3) -> CurrentWorkspace:
    return CurrentWorkspace(id=workspace_id, name="Ana's workspace", boards=boards, members=members)


@pytest.mark.unit
class TestVisitorScreen:
    def test_a_visitor_without_an_account_creates_one(self) -> None:
        assert visitor_screen(account_exists=False) is AcceptScreen.SIGN_UP

    def test_a_visitor_with_an_account_signs_in(self) -> None:
        assert visitor_screen(account_exists=True) is AcceptScreen.SIGN_IN


@pytest.mark.unit
class TestSignedInScreen:
    def test_another_account_is_asked_to_switch(self) -> None:
        screen = signed_in_screen(INVITED, TARGET, "bia@example.com", current=None)

        assert screen is AcceptScreen.WRONG_ACCOUNT

    def test_the_email_matches_without_case(self) -> None:
        screen = signed_in_screen(INVITED, TARGET, " Ana@Example.com", current=None)

        assert screen is AcceptScreen.JOIN

    def test_the_right_account_without_a_workspace_joins(self) -> None:
        assert signed_in_screen(INVITED, TARGET, INVITED, current=None) is AcceptScreen.JOIN

    def test_an_empty_workspace_of_their_own_is_left_behind(self) -> None:
        screen = signed_in_screen(INVITED, TARGET, INVITED, current=_current())

        assert screen is AcceptScreen.JOIN_LEAVING_EMPTY

    @pytest.mark.parametrize(("boards", "members"), [(1, 1), (0, 2), (3, 4)])
    def test_a_workspace_with_boards_or_people_refuses(self, boards: int, members: int) -> None:
        current = _current(boards=boards, members=members)

        assert signed_in_screen(INVITED, TARGET, INVITED, current=current) is AcceptScreen.REFUSED

    def test_a_member_of_the_workspace_already_is_told_so(self) -> None:
        current = _current(boards=2, members=3, workspace_id=TARGET)

        screen = signed_in_screen(INVITED, TARGET, INVITED, current=current)

        assert screen is AcceptScreen.ALREADY_MEMBER


@pytest.mark.unit
class TestCheckCanAccept:
    @pytest.mark.parametrize("screen", [AcceptScreen.JOIN, AcceptScreen.JOIN_LEAVING_EMPTY])
    def test_joining_passes(self, screen: AcceptScreen) -> None:
        check_can_accept(screen)  # does not raise

    @pytest.mark.parametrize(
        ("screen", "error", "message"),
        [
            (AcceptScreen.WRONG_ACCOUNT, WrongAccount, r"This invite is for another email\."),
            (AcceptScreen.REFUSED, WorkspaceNotEmpty, r"You already have a workspace\."),
            (AcceptScreen.ALREADY_MEMBER, AlreadyMember, r"You are already in this workspace\."),
        ],
    )
    def test_every_other_screen_raises_why(
        self, screen: AcceptScreen, error: type[Exception], message: str
    ) -> None:
        with pytest.raises(error, match=message):
            check_can_accept(screen)


@pytest.mark.unit
class TestMaskEmail:
    @pytest.mark.parametrize(
        ("email", "masked"),
        [
            ("joao@acme.com", "j•••@acme.com"),
            ("a@b.io", "a•••@b.io"),
        ],
    )
    def test_keeps_the_first_letter_and_the_domain(self, email: str, masked: str) -> None:
        assert mask_email(email) == masked


@pytest.mark.unit
class TestUsernameFor:
    def test_is_the_email(self) -> None:
        assert username_for("ana@example.com", 12) == "ana@example.com"

    def test_an_email_longer_than_a_username_names_the_invitation(self) -> None:
        email = "a" * 140 + "@example.com"

        assert username_for(email, 12) == "invited-12"

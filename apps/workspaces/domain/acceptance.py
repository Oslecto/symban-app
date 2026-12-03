"""Accepting an invitation (K141.3, approval #56 option B).

Which screen the accept page shows, and whether accepting may go ahead.
For now a person belongs to one workspace (Membership.user is unique), so
someone who already has a workspace may only leave it behind when it is
empty and theirs alone: no boards and no other people. Several
workspaces per person is a Backlog card.
"""

from dataclasses import dataclass
from enum import StrEnum

from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import (
    AlreadyMember,
    WorkspaceError,
    WorkspaceNotEmpty,
    WrongAccount,
)

# Mirrors User.username's max_length (Django's default user).
MAX_USERNAME_LENGTH = 150


class AcceptScreen(StrEnum):
    SIGN_UP = "sign_up"
    SIGN_IN = "sign_in"
    WRONG_ACCOUNT = "wrong_account"
    JOIN = "join"
    # Joining deletes the person's current workspace: empty and theirs alone.
    JOIN_LEAVING_EMPTY = "join_leaving_empty"
    REFUSED = "refused"
    ALREADY_MEMBER = "already_member"


@dataclass(frozen=True)
class CurrentWorkspace:
    """The workspace a signed-in person is in now, as accepting weighs it."""

    id: int
    name: str
    boards: int
    members: int

    @property
    def is_empty_and_alone(self) -> bool:
        return self.boards == 0 and self.members == 1


@dataclass(frozen=True)
class InvitationPage:
    """What the accept page shows for a usable link."""

    screen: AcceptScreen
    workspace_name: str
    # None when the person who invited was deleted since.
    invited_by: str | None
    email: str
    role: Role
    # The signed-in person's workspace now, if any.
    current_workspace: str | None

    @property
    def masked_email(self) -> str:
        return mask_email(self.email)


def visitor_screen(account_exists: bool) -> AcceptScreen:
    """Nobody signed in: sign in when the invited email has an account,
    else create one. Only someone holding the emailed link gets this far,
    and the link went to that address, so this tells nobody else whether
    it has an account."""
    return AcceptScreen.SIGN_IN if account_exists else AcceptScreen.SIGN_UP


def signed_in_screen(
    invited_email: str, workspace_id: int, email: str, current: CurrentWorkspace | None
) -> AcceptScreen:
    """A signed-in person with `email` in `current` (None: no workspace,
    e.g. removed from one) opening an invitation to `workspace_id` for
    `invited_email` (stored normalised)."""
    if email.strip().lower() != invited_email:
        return AcceptScreen.WRONG_ACCOUNT
    if current is None:
        return AcceptScreen.JOIN
    if current.id == workspace_id:
        return AcceptScreen.ALREADY_MEMBER
    if current.is_empty_and_alone:
        return AcceptScreen.JOIN_LEAVING_EMPTY
    return AcceptScreen.REFUSED


_REFUSALS: dict[AcceptScreen, type[WorkspaceError]] = {
    AcceptScreen.WRONG_ACCOUNT: WrongAccount,
    AcceptScreen.REFUSED: WorkspaceNotEmpty,
    AcceptScreen.ALREADY_MEMBER: AlreadyMember,
}


def check_can_accept(screen: AcceptScreen) -> None:
    """Raises WrongAccount, WorkspaceNotEmpty or AlreadyMember unless the
    screen is one that joins."""
    refusal = _REFUSALS.get(screen)
    if refusal is not None:
        raise refusal()


def mask_email(email: str) -> str:
    """ "joao@acme.com" -> "j•••@acme.com": enough for the person to
    recognise the address on the wrong-account screen, without spelling it
    out to whoever is signed in."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}•••@{domain}"


def username_for(email: str, invitation_id: int) -> str:
    """The username of an account made by accepting: its email (people sign
    in by email; the username only shows in the admin), or, for an email
    longer than a username may be, one named after the invitation."""
    if len(email) <= MAX_USERNAME_LENGTH:
        return email
    return f"invited-{invitation_id}"

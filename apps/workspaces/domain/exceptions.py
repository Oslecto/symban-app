class WorkspaceError(Exception):
    """Base class for every workspaces domain error."""


class MemberNotFound(WorkspaceError):
    """No person with that id in this workspace (also a person of another
    workspace: the caller learns nothing about it)."""

    def __init__(self) -> None:
        super().__init__("This person is not a member of the workspace.")


class NotAnOwner(WorkspaceError):
    """Only an owner manages the people of a workspace (K141)."""

    def __init__(self) -> None:
        super().__init__("Only owners can invite people, change roles or remove people.")


class LastOwner(WorkspaceError):
    """A workspace always keeps at least one owner (K141)."""

    def __init__(self) -> None:
        super().__init__("The workspace needs at least one owner. Make someone else owner first.")


class CannotRemoveYourself(WorkspaceError):
    """Leaving a workspace is not a capability yet (K141 backlog): an
    owner removes other people only."""

    def __init__(self) -> None:
        super().__init__("You cannot remove yourself from the workspace.")


class BlankInviteEmail(WorkspaceError):
    """An invite names no email."""

    def __init__(self) -> None:
        super().__init__("Enter the email addresses to invite.")


class TooManyInviteEmails(WorkspaceError):
    """One invite names more addresses than it may (K437)."""

    def __init__(self, cap: int) -> None:
        super().__init__(f"Paste at most {cap} addresses at a time.")


class TooManyInvitations(WorkspaceError):
    """The owner, or the workspace, already asked to send its quota of
    invitation emails (K145). New invites and resends count together."""

    def __init__(self) -> None:
        super().__init__("Too many invitations were sent recently. Try again later.")


class InvitationNotFound(WorkspaceError):
    """No pending invitation with that id in this workspace (also one of
    another workspace: the caller learns nothing about it)."""

    def __init__(self) -> None:
        super().__init__("This invitation is not pending in the workspace.")


class InvitationUnusable(WorkspaceError):
    """The invite link names no pending invitation: wrong, expired, revoked
    or already used. One error for all of them, so the page says the same
    and reveals nothing about the workspace or the email (K141.3)."""

    def __init__(self) -> None:
        super().__init__("This invite no longer works.")


class WrongAccount(WorkspaceError):
    """The signed-in person's email is not the invitation's."""

    def __init__(self) -> None:
        super().__init__("This invite is for another email.")


class WorkspaceNotEmpty(WorkspaceError):
    """The person's workspace has boards or other people: for now a person
    belongs to one workspace (Membership.user is unique), and only an empty
    workspace of their own is left behind on accepting (approval #56)."""

    def __init__(self) -> None:
        super().__init__("You already have a workspace.")


class AlreadyMember(WorkspaceError):
    """The signed-in person is a member of the invitation's workspace."""

    def __init__(self) -> None:
        super().__init__("You are already in this workspace.")


class AccountExists(WorkspaceError):
    """Creating an account for an email that already has one."""

    def __init__(self) -> None:
        super().__init__("This email already has an account. Sign in to accept the invite.")


class SignupClosed(WorkspaceError):
    """Sign-up is switched off (SIGNUP_ENABLED), or this deployment cannot
    send its email or check for bots (K166.1)."""

    def __init__(self) -> None:
        super().__init__("Sign-up is not open.")


class SignupLinkUnusable(WorkspaceError):
    """The sign-up link is wrong, expired or already used. One outcome for
    all, so the page reveals nothing about the address (K166.1)."""

    def __init__(self) -> None:
        super().__init__("This sign-up link no longer works.")


class PendingSignupNotFound(WorkspaceError):
    """The sign-up row a job names is gone (purged after it expired)."""


class InvalidTeamName(WorkspaceError):
    """A team name that is blank or too long (K398)."""


class TeamNameTaken(WorkspaceError):
    """Two teams of a workspace never share a name, whatever the case."""

    def __init__(self) -> None:
        super().__init__("There is already a team with this name.")


class TeamNotFound(WorkspaceError):
    """No team with that id in this workspace (also another workspace's:
    the caller learns nothing about it)."""

    def __init__(self) -> None:
        super().__init__("Team not found.")


class OnlyOwnersManageTeams(WorkspaceError):
    """Only a workspace Owner creates, renames or deletes a team (K398,
    request 464 default 5)."""

    def __init__(self) -> None:
        super().__init__("Only a workspace Owner creates, renames or deletes teams.")


class TeamChangeNotAllowed(WorkspaceError):
    """Only a workspace Owner or a leader of the team changes its people
    and leaders (K398, request 464 default 5); never an agent."""

    def __init__(self) -> None:
        super().__init__("Only a workspace Owner or a leader of this team can change its people.")


class NotInTeam(WorkspaceError):
    """The person is not in the team, so they cannot lead it."""

    def __init__(self) -> None:
        super().__init__("This person is not in the team.")


class TeamHasBoards(WorkspaceError):
    """A team with boards is not deleted (request 464 default 7): its
    boards move to another team or another access first."""

    def __init__(self, board_names: tuple[str, ...]) -> None:
        self.board_names = board_names
        names = ", ".join(board_names)
        super().__init__(f"This team still has boards: {names}. Change their team or access first.")

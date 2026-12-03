class BoardError(Exception):
    """Base class for every boards domain error."""


class InvalidBoardName(BoardError):
    pass


class InvalidKeyPrefix(BoardError):
    pass


class BoardNameAlreadyTaken(BoardError):
    """Board names are unique per workspace, ignoring case."""

    def __init__(self) -> None:
        super().__init__("A board with this name already exists in this workspace.")


class ArchivedBoardHasName(BoardNameAlreadyTaken):
    """The name belongs to an archived board: it stays reserved, so the
    board can come back under its own name (K157, item 15)."""

    def __init__(self) -> None:
        BoardError.__init__(self, "An archived board already has this name.")


class BoardChangeRequired(BoardError):
    """update_board names no field to change (K157.2)."""

    def __init__(self) -> None:
        super().__init__("Give a new name, archived, fields or rotate_watch_url.")


class BoardArchived(BoardError):
    """A write on an archived board (K157.4): nothing changes until it is
    unarchived. Not transient: retrying fails the same way."""

    def __init__(self, board_id: int) -> None:
        super().__init__("This board is archived. Unarchive it first.")
        # Where the web views send the person: the board's settings (K157.5).
        self.board_id = board_id


class BoardNotFound(BoardError):
    """No such board in the caller's workspace (another workspace's board
    looks the same as a missing one, so ids do not leak across workspaces).
    A board the caller may not open reads the same too (K395)."""

    @classmethod
    def in_workspace(cls, board_id: int) -> "BoardNotFound":
        return cls(f"Board {board_id} not found in this workspace.")


class ColumnNotFound(BoardError):
    """No column with that id on a board of this workspace."""

    def __init__(self) -> None:
        super().__init__("Column not found.")


class UnknownBoardTemplate(BoardError):
    pass


class UnknownProcessArea(BoardError):
    """The onboarding guide (K148) has no process model with that key."""


class InvalidColumnName(BoardError):
    pass


class InvalidColumnOrder(BoardError):
    pass


class ColumnHasTasks(BoardError):
    pass


class ColumnHasIntegrations(BoardError):
    pass


class InvalidTargetColumn(BoardError):
    pass


class BoardNeedsAColumn(BoardError):
    pass


class LiveUpdatesUnavailable(BoardError):
    """The channel layer (Redis) cannot be reached: open boards fall back
    to polling (K38.5)."""


class ColumnNameNotFound(BoardError):
    """No column of the board has the name an agent typed (K71). The
    message lists the board's columns, so the next call can get it right."""


class ColumnNameAmbiguous(BoardError):
    """Column names need not be unique: the typed name matches several
    columns of the board, so only a column id says which (K71)."""


class ColumnNameNeedsBoard(BoardError):
    """A column name is looked up on one board: the board, or the parent
    task's board, has to be given with it (K71)."""

    def __init__(self) -> None:
        super().__init__("column_name needs board_id or parent_id.")


class BoardIdWithoutColumnName(BoardError):
    """A board id only says where to look a column name up; a column id
    already names its board (K71)."""

    def __init__(self) -> None:
        super().__init__("board_id is only used with column_name.")


class LastActiveBoard(BoardError):
    """Archiving would leave the workspace without an active board (K157)."""

    def __init__(self) -> None:
        super().__init__("A workspace keeps at least one active board.")


class LastPrivateMember(BoardError):
    """Removing them would leave a private board to the workspace Owners
    only (K395.6): nobody who works on it could open it."""

    def __init__(self) -> None:
        super().__init__("A private board keeps at least one member.")


class AccessChangeNotAllowed(BoardError):
    """Only the board's creator, a leader of its team (K398.4) or a
    workspace Owner changes who opens it (K395.6)."""

    def __init__(self) -> None:
        super().__init__(
            "Only the board's creator, its team's leaders or a workspace Owner can change"
            " its access."
        )


class TeamRequired(BoardError):
    """A Team board names its team (K398.4)."""

    def __init__(self) -> None:
        super().__init__("Choose a team for a team board.")


class TeamNotAvailable(BoardError):
    """The team is not one the person may give the board (K398.4): a team
    of the workspace they are in, or the board's own; any team for an
    Owner. Also a team of another workspace or one that does not exist:
    the person learns nothing about it."""

    def __init__(self) -> None:
        super().__init__("Choose one of your teams.")


class NotAWorkspacePerson(BoardError):
    """A board member is a person of the board's workspace (K395.6):
    bringing someone in from outside is a workspace invitation."""

    def __init__(self) -> None:
        super().__init__("Only people of this workspace can be added to a board.")


class InvalidCardFields(BoardError):
    """A board's card fields (K257) break a rule: a name, a key, a type,
    the options of a select or how many show on the card."""


class CardFieldTypeChanged(BoardError):
    """An active field keeps its type (K257): its values were written for it."""


class RemovedFieldRetyped(BoardError):
    """A removed field sent back with another type (K444) needs a
    confirmation: its old values are dropped."""


class TooManyWatches(BoardError):
    """The board's public version URL was asked more than WATCH_LIMIT
    allows (K284): try again in `retry_after` seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many requests. Try again later.")
        self.retry_after = retry_after


class BoardNeedsAPerson(BoardError):
    """A board created over MCP has the person behind the credential as
    its creator and first member (K395.7): an agent token, or a workspace
    credential whose person is gone from the workspace, has nobody."""

    def __init__(self) -> None:
        super().__init__("Create the board on the page or from a person's connection.")

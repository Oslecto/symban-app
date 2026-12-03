from dataclasses import dataclass
from datetime import datetime

from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.card_fields import FieldSpec
from apps.boards.domain.templates import DEFAULT_TEMPLATE


@dataclass(frozen=True)
class BoardData:
    """Intent to create a board, as typed by the user. Not yet validated:
    `template` is a BoardTemplate key, `key_prefix` the prefix of its card
    keys."""

    name: str
    template: str = DEFAULT_TEMPLATE
    # K68: blank means the default, the first letter of the name.
    key_prefix: str = ""
    # K395.6: who opens it; the page asks, the MCP gives no choice (K395.7):
    # its boards open to the workspace (K452).
    visibility: BoardVisibility = BoardVisibility.WORKSPACE
    # K398.5: its team (Team needs one, Private may have one); the page
    # asks, the MCP gives none.
    team_id: int | None = None


@dataclass(frozen=True)
class UpdatedBoard:
    """What update_board answers: the board, its name and whether it is
    archived after the call, and whether the call changed anything. A
    replayed event answers the first call's result, not the board now."""

    id: int
    name: str
    archived: bool = False
    changed: bool = True
    # The board's card fields after the call (K257), when it sent them.
    fields: tuple[FieldSpec, ...] | None = None


@dataclass(frozen=True)
class RemovedColumn:
    """What remove_column did: the column gone and, when it held tasks, the
    column they moved to and their ids, top to bottom."""

    column_id: int
    target_column_id: int | None
    moved_task_ids: tuple[int, ...]


@dataclass(frozen=True)
class ArchivedBoard:
    """An archived board as its list and summary page show it (K157.6):
    how many tasks it holds (on the board, not archived), when it was
    archived and by whom. `archived_by` is blank when no one is named (a
    workspace token, or the person or agent since deleted)."""

    id: int
    name: str
    task_count: int
    archived_at: datetime
    archived_by: str


@dataclass(frozen=True)
class BoardFields:
    """What setting a board's card fields answers (K257): the active
    fields after the call, in order, and whether the call changed them."""

    board_id: int
    fields: tuple[FieldSpec, ...]
    changed: bool

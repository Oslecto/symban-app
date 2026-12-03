"""Finding a column by the name an agent types instead of its id (K71).

Column ids do not follow the order on screen, so agents that guess ids
move cards to the wrong column. A name is compared ignoring case, accents
and extra spaces, and only an exact match counts: a prefix or a near miss
would send the card to the wrong column, the very bug this fixes. Pure, so
the move and create use cases share it.
"""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from apps.boards.domain.exceptions import ColumnNameAmbiguous, ColumnNameNotFound


@dataclass(frozen=True)
class ColumnChoice:
    """One column of the board a name is looked up on."""

    id: int
    name: str
    position: int


@dataclass(frozen=True)
class ColumnName:
    """A column given by its name; a column given by its id is a plain int.
    A use case takes `int | ColumnName`, so a call can never name both."""

    text: str


def column_name_key(name: str) -> str:
    """What two names must share to be the same column. Casefold first:
    some letters fold into a base letter plus a combining mark (İ), which
    the decomposition then drops."""
    decomposed = unicodedata.normalize("NFKD", name.casefold())
    bare = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(bare.split())


def match_column(name: ColumnName, board_name: str, columns: Sequence[ColumnChoice]) -> int:
    """The id of the one column of the board with that name. Raises ColumnNameNotFound
    or ColumnNameAmbiguous, each listing columns in the order on screen with
    their ids, so the agent can fix its next call without reading the board."""
    ordered = sorted(columns, key=lambda column: column.position)
    key = column_name_key(name.text)
    matches = [column for column in ordered if column_name_key(column.name) == key]
    if len(matches) == 1:
        return matches[0].id
    if not matches:
        raise ColumnNameNotFound(
            f'Column "{name.text}" not found on board "{board_name}". Columns: {_listing(ordered)}.'
        )
    raise ColumnNameAmbiguous(
        f'Column name "{name.text}" matches {len(matches)} columns on board "{board_name}": '
        f"{_listing(matches)}. Use column_id."
    )


def _listing(columns: Sequence[ColumnChoice]) -> str:
    return ", ".join(f"{column.name} ({column.id})" for column in columns)

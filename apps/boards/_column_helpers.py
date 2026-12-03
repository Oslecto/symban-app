"""Test helpers for the column edit use cases (#13)."""

from django.db import connection

from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.workspaces.factories import WorkspaceFactory


def new_board(workspace_id: int | None = None, name: str = "Dev") -> tuple[int, int, list[int]]:
    """A To do / Doing / Done board: (workspace id, board id, column ids)."""
    workspace_id = workspace_id or WorkspaceFactory.create().id
    board = create_board.execute(workspace_id, BoardData(name=name))
    return workspace_id, board.id, [c.id for c in list_columns.execute(workspace_id, board.id)]


def layout(workspace_id: int, board_id: int) -> list[tuple[str, int]]:
    """The board's (column name, position) pairs, left to right."""
    return [(c.name, c.position) for c in list_columns.execute(workspace_id, board_id)]


def check_deferred_constraints() -> None:
    """The unique position constraints are deferred and the test
    transaction never commits: force the check the commit would do."""
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

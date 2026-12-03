from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.changes import SETTLING_WINDOW, ChangesPage
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import (
    add_comment,
    archive_task,
    create_task,
    get_board_version,
    list_changes,
    move_task,
)
from apps.workspaces.factories import WorkspaceFactory, a_person

LATER = timedelta(days=1)


@pytest.fixture
def clock() -> Iterator[mock.MagicMock]:
    """`now` as list_changes sees it; a day ahead by default, so every
    entry is settled."""
    with mock.patch("apps.tasks.usecases.list_changes.now") as now:
        now.return_value = timezone.now() + LATER
        yield now


class Board:
    """A workspace with the board `id` (task `task` in its first column,
    `done` its second column), another board and another workspace."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.id = create_board.execute(self.workspace_id, BoardData(name="Sales")).id
        self.agent = AgentFactory.create(workspace_id=self.workspace_id)
        columns = list_columns.execute(self.workspace_id, self.id)
        self.column, self.done = columns[0], columns[1]
        self.task = self.create("Call", self.column.id)

    def create(self, title: str, column_id: int, workspace_id: int | None = None) -> int:
        return create_task.execute(
            workspace_id or self.workspace_id, column_id, TaskData(title=title), actor=a_person()
        ).id

    def comment(self, text: str = "On it", task_id: int | None = None) -> int:
        return add_comment.execute(
            self.workspace_id, task_id or self.task, text, actor=Actor.agent(self.agent.id)
        ).id

    def cursor(self) -> int:
        return get_board_version.execute(self.workspace_id, self.id).cursor

    def changes(self, since: int, limit: int = 50) -> ChangesPage:
        return list_changes.execute(self.workspace_id, self.id, since, limit)


@pytest.fixture
def board(db: None) -> Board:
    return Board()


def ids(page: ChangesPage) -> list[int]:
    return [change.entry.id for change in page.changes]


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("clock")
class TestListChanges:
    def test_lists_the_entries_after_since_oldest_first_with_their_task_as_it_is_now(
        self, board: Board
    ) -> None:
        since = board.cursor()
        comment = board.comment("Started")
        move_task.execute(board.workspace_id, board.task, board.done.id, 0, actor=a_person())
        archive_task.execute(board.workspace_id, board.task, actor=a_person())

        page = board.changes(since)

        assert [c.entry.kind.value for c in page.changes] == ["comment", "moved", "archived"]
        assert ids(page)[0] == comment
        assert ids(page) == sorted(ids(page))
        first = page.changes[0]
        assert (first.entry.text, first.entry.author.id) == ("Started", board.agent.id)
        assert {c.task for c in page.changes} == {first.task}
        task = first.task
        assert (task.id, task.title, task.column_id, task.column_name, task.archived) == (
            board.task,
            "Call",
            board.done.id,
            board.done.name,
            True,
        )
        moved = page.changes[1].entry.payload
        assert (moved["from_column"]["id"], moved["to_column"]["id"]) == (
            board.column.id,
            board.done.id,
        )
        assert (page.board_id, page.board_name) == (board.id, "Sales")
        assert (page.cursor, page.has_more) == (ids(page)[-1], False)

    def test_since_the_current_cursor_is_empty_and_keeps_the_cursor(self, board: Board) -> None:
        board.comment()
        since = board.cursor()

        page = board.changes(since)

        assert (page.changes, page.cursor, page.has_more) == ((), since, False)

    def test_never_lists_entries_of_another_board_or_workspace(self, board: Board) -> None:
        since = board.cursor()
        other_board = create_board.execute(board.workspace_id, BoardData(name="Ops")).id
        board.create("Elsewhere", list_columns.execute(board.workspace_id, other_board)[0].id)
        other_workspace = create_board.execute(WorkspaceFactory.create().id, BoardData(name="X"))
        board.create(
            "Far away",
            list_columns.execute(other_workspace.workspace_id, other_workspace.id)[0].id,
            other_workspace.workspace_id,
        )
        mine = board.comment()

        assert ids(board.changes(since)) == [mine]

    def test_a_board_of_another_workspace_is_not_found(self, board: Board) -> None:
        with pytest.raises(BoardNotFound):
            list_changes.execute(board.workspace_id + 1, board.id, 0, 50)

    def test_reads_everything_in_pages_without_losing_or_repeating_an_entry(
        self, board: Board
    ) -> None:
        since = board.cursor()
        written = [board.comment(f"#{n}") for n in range(120)]

        pages = []
        cursor, has_more = since, True
        while has_more:
            page = board.changes(cursor, limit=50)
            pages.append(ids(page))
            cursor, has_more = page.cursor, page.has_more

        assert [len(p) for p in pages] == [50, 50, 20]
        assert [i for p in pages for i in p] == written
        assert cursor == written[-1]

    @pytest.mark.parametrize(("entries", "limit"), [(1, 1), (50, 50)])
    def test_reads_in_a_constant_number_of_queries(
        self,
        board: Board,
        entries: int,
        limit: int,
        django_assert_num_queries: Callable[[int], object],
    ) -> None:
        since = board.cursor()
        for n in range(entries):
            board.comment(f"#{n}")

        with django_assert_num_queries(2):  # type: ignore[attr-defined] # a context manager
            page = board.changes(since, limit)

        assert len(page.changes) == entries


@pytest.mark.integration
@pytest.mark.django_db
class TestSettlingWindow:
    def test_the_cursor_stops_before_the_first_entry_younger_than_the_window(
        self, board: Board, clock: mock.MagicMock
    ) -> None:
        since = board.cursor()
        written = [board.comment(f"#{n}") for n in range(3)]
        settled_at = self._created_at(board, since, written[0])
        clock.return_value = settled_at + SETTLING_WINDOW

        page = board.changes(since)

        # The fresh entries are listed, but the cursor stays before them.
        assert (ids(page), page.cursor) == (written, written[0])
        assert ids(board.changes(page.cursor)) == written[1:]

    def test_the_cursor_does_not_move_while_every_entry_is_fresh(
        self, board: Board, clock: mock.MagicMock
    ) -> None:
        since = board.cursor()
        written = board.comment()
        clock.return_value = self._created_at(board, since, written)

        page = board.changes(since)

        assert (ids(page), page.cursor) == ([written], since)

    def _created_at(self, board: Board, since: int, entry_id: int) -> datetime:
        page = board.changes(since)
        return next(c.entry.created_at for c in page.changes if c.entry.id == entry_id)

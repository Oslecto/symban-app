from collections.abc import Callable
from contextlib import AbstractContextManager

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.boards._column_helpers import new_board
from apps.boards.domain.exceptions import BoardNotFound, ColumnNotFound
from apps.tasks._field_filter_helpers import field_board
from apps.tasks._filter_helpers import filter_board, more_stalled
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import AgentNotOnBoard, InvalidCursor, PersonNotInWorkspace
from apps.tasks.domain.filters import TaskFilter
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import archive_task, create_task, list_tasks, list_tasks_page, move_task
from apps.workspaces.factories import WorkspaceFactory, a_person


def add_tasks(workspace_id: int, column_id: int, *titles: str) -> list[int]:
    return [
        create_task.execute(workspace_id, column_id, TaskData(title=title), actor=a_person()).id
        for title in titles
    ]


@pytest.mark.integration
@pytest.mark.django_db
class TestListTasksPage:
    def test_reads_the_board_by_task_id_page_after_page(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board()
        # Created out of the board order: the pages follow ids, not columns.
        ids = add_tasks(workspace_id, doing, "A", "B") + add_tasks(workspace_id, todo, "C")
        _, _, (other_todo, _, _) = new_board(workspace_id, name="Other")
        add_tasks(workspace_id, other_todo, "Not this board")

        first = list_tasks_page.execute(workspace_id, board_id, limit=2)
        assert first.next_cursor is not None
        second = list_tasks_page.execute(workspace_id, board_id, limit=2, cursor=first.next_cursor)

        assert [task.id for task in first.tasks] == ids[:2]
        assert first.has_more
        assert [task.id for task in second.tasks] == ids[2:]
        assert (second.next_cursor, second.has_more) == (None, False)

    def test_a_full_last_page_says_there_is_no_more(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        ids = add_tasks(workspace_id, todo, "A", "B")

        page = list_tasks_page.execute(workspace_id, board_id, limit=2)

        assert [task.id for task in page.tasks] == ids
        assert (page.next_cursor, page.has_more) == (None, False)

    def test_a_task_moved_between_two_pages_is_read_once(self) -> None:
        workspace_id, board_id, (todo, doing, done) = new_board()
        ids = add_tasks(workspace_id, todo, "A", "B", "C", "D")

        first = list_tasks_page.execute(workspace_id, board_id, limit=2)
        # Meanwhile another agent moves a read task and an unread one around.
        move_task.execute(workspace_id, ids[3], doing, 0, actor=a_person())
        move_task.execute(workspace_id, ids[0], done, 0, actor=a_person())
        move_task.execute(workspace_id, ids[2], todo, 0, actor=a_person())
        assert first.next_cursor is not None
        second = list_tasks_page.execute(workspace_id, board_id, limit=2, cursor=first.next_cursor)

        read = [task.id for task in first.tasks + second.tasks]
        assert read == ids

    def test_filters_by_column_and_leaves_archived_tasks_out_unless_asked(self) -> None:
        workspace_id, board_id, (todo, doing, _) = new_board()
        kept, archived = add_tasks(workspace_id, todo, "Kept", "Archived")
        add_tasks(workspace_id, doing, "Elsewhere")
        archive_task.execute(workspace_id, archived, actor=a_person())

        plain = list_tasks_page.execute(workspace_id, board_id, todo, limit=10)
        everything = list_tasks_page.execute(
            workspace_id, board_id, todo, include_archived=True, limit=10
        )

        assert [task.id for task in plain.tasks] == [kept]
        assert [task.id for task in everything.tasks] == [kept, archived]

    def test_a_cursor_without_a_limit_reads_a_default_page(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        ids = add_tasks(workspace_id, todo, *(f"T{n}" for n in range(102)))
        first = list_tasks_page.execute(workspace_id, board_id, limit=1)
        assert first.next_cursor is not None

        second = list_tasks_page.execute(workspace_id, board_id, cursor=first.next_cursor)

        assert [task.id for task in second.tasks] == ids[1:101]
        assert second.has_more

    def test_compact_tasks_do_not_load_the_description(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        add_tasks(workspace_id, todo, "A")

        (task,) = list_tasks_page.execute(workspace_id, board_id, compact=True, limit=1).tasks

        deferred = task.get_deferred_fields()
        assert "description" in deferred
        assert not deferred & {"title", "column_id", "position", "archived_at", "parent_id"}

    def test_reads_a_page_of_any_size_in_the_same_queries(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        add_tasks(workspace_id, todo, *(f"T{n}" for n in range(100)))

        counts = []
        for limit in (1, 100):
            with CaptureQueriesContext(connection) as queries:
                list_tasks_page.execute(workspace_id, board_id, compact=True, limit=limit)
            counts.append(len(queries))

        assert counts[0] == counts[1]

    @pytest.mark.parametrize("change", ["board", "column", "include_archived", "compact"])
    def test_a_cursor_of_another_board_or_filter_is_refused(self, change: str) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        _, other_board, _ = new_board(workspace_id, name="Other")
        add_tasks(workspace_id, todo, "A", "B")
        cursor = list_tasks_page.execute(workspace_id, board_id, limit=1).next_cursor
        assert cursor is not None
        with pytest.raises(InvalidCursor):
            list_tasks_page.execute(
                workspace_id,
                other_board if change == "board" else board_id,
                todo if change == "column" else None,
                include_archived=change == "include_archived",
                compact=change == "compact",
                limit=1,
                cursor=cursor,
            )

    def test_refuses_a_board_of_another_workspace_and_a_column_of_another_board(self) -> None:
        workspace_id, board_id, _ = new_board()
        _, _, (other_todo, _, _) = new_board(workspace_id, name="Other")

        with pytest.raises(BoardNotFound):
            list_tasks_page.execute(WorkspaceFactory.create().id, board_id, limit=1)
        with pytest.raises(ColumnNotFound):
            list_tasks_page.execute(workspace_id, board_id, other_todo, limit=1)


@pytest.mark.integration
@pytest.mark.django_db
class TestTopLevelOnlyPages:
    def test_pages_hold_only_tasks_without_a_parent(self) -> None:
        # Filtered by the query, so a page of 2 holds 2 such tasks (K82).
        family = a_family()
        family.subtask("Spec", family.todo)
        family.subtask("Build", family.doing)
        alone = TaskFactory.create(title="Alone", key="K60", column=family.doing)
        later = TaskFactory.create(title="Later", key="K61", column=family.done)

        first = list_tasks_page.execute(
            family.workspace_id, family.board_id, top_level_only=True, limit=2
        )
        assert first.next_cursor is not None
        second = list_tasks_page.execute(
            family.workspace_id,
            family.board_id,
            top_level_only=True,
            limit=2,
            cursor=first.next_cursor,
        )

        assert [t.pk for t in first.tasks] == [family.parent.pk, alone.pk]
        assert [t.pk for t in second.tasks] == [later.pk]
        assert not second.has_more

    def test_a_cursor_needs_the_same_top_level_only(self) -> None:
        workspace_id, board_id, (todo, _, _) = new_board()
        add_tasks(workspace_id, todo, "A", "B")
        cursor = list_tasks_page.execute(workspace_id, board_id, limit=1).next_cursor
        assert cursor is not None

        with pytest.raises(InvalidCursor):
            list_tasks_page.execute(
                workspace_id, board_id, top_level_only=True, limit=1, cursor=cursor
            )

    @pytest.mark.parametrize("include_archived", [False, True])
    def test_pages_and_the_plain_list_keep_the_same_tasks(self, include_archived: bool) -> None:
        # The plain list filters with is_top_level, pages in the query: the
        # two must not drift apart (review of #176).
        family = a_family()
        family.subtask("Spec", family.todo)
        family.subtask("Build", family.doing)
        family.subtask("Dropped", family.doing, archived=True)
        TaskFactory.create(title="Alone", key="K60", column=family.doing)
        alone = TaskFactory.create(title="Later", key="K61", column=family.done)
        archive_task.execute(family.workspace_id, alone.pk, actor=a_person())
        plain = list_tasks.execute(
            family.workspace_id,
            family.board_id,
            include_archived=include_archived,
            top_level_only=True,
        )
        paged, cursor = [], None
        while True:
            page = list_tasks_page.execute(
                family.workspace_id,
                family.board_id,
                limit=1,
                cursor=cursor,
                include_archived=include_archived,
                top_level_only=True,
            )
            paged += page.tasks
            if not page.has_more:
                break
            cursor = page.next_cursor

        assert plain
        assert sorted(t.pk for t in paged) == sorted(t.pk for t in plain)


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskFilter:
    """K176: the filters narrow the query, so a page stays full."""

    def test_a_filtered_page_stays_full_and_its_cursor_needs_the_same_filter(self) -> None:
        board = filter_board()
        not_waiting = TaskFilter(waiting=False)

        first = list_tasks_page.execute(
            board.workspace_id, board.board_id, limit=2, task_filter=not_waiting
        )
        assert first.next_cursor is not None
        second = list_tasks_page.execute(
            board.workspace_id,
            board.board_id,
            limit=2,
            cursor=first.next_cursor,
            task_filter=not_waiting,
        )

        assert [task.id for task in first.tasks] == [board.stalled, board.working]
        assert [task.id for task in second.tasks] == [board.stopped, board.unassigned]
        assert second.has_more is False
        with pytest.raises(InvalidCursor):
            list_tasks_page.execute(
                board.workspace_id,
                board.board_id,
                cursor=first.next_cursor,
                task_filter=TaskFilter(waiting=True),
            )

    def test_each_filter_and_the_agent_check_apply_to_pages_too(self) -> None:
        board = filter_board()
        mine = TaskFilter(assignee_agent_id=board.dev, agent_status=AgentStatus.WORKING)

        page = list_tasks_page.execute(
            board.workspace_id, board.board_id, limit=10, compact=True, task_filter=mine
        )
        stalled = list_tasks_page.execute(
            board.workspace_id, board.board_id, limit=10, task_filter=TaskFilter(stalled=True)
        )

        assert [task.id for task in page.tasks] == [board.stalled, board.working]
        assert [task.id for task in stalled.tasks] == [board.stalled]
        with pytest.raises(AgentNotOnBoard):
            list_tasks_page.execute(
                board.workspace_id,
                board.board_id,
                limit=10,
                task_filter=TaskFilter(assignee_agent_id=999_999),
            )

    def test_person_and_text_filters_page_with_their_cursor(self) -> None:
        board = filter_board()
        text = TaskFilter(q="ing")

        first = list_tasks_page.execute(
            board.workspace_id, board.board_id, limit=1, compact=True, task_filter=text
        )
        assert first.next_cursor is not None
        second = list_tasks_page.execute(
            board.workspace_id,
            board.board_id,
            limit=1,
            compact=True,
            cursor=first.next_cursor,
            task_filter=text,
        )
        person = list_tasks_page.execute(
            board.workspace_id,
            board.board_id,
            limit=10,
            task_filter=TaskFilter(assignee_person_id=board.person),
        )

        assert [task.id for task in first.tasks + second.tasks] == [board.working, board.waiting]
        assert second.has_more is False
        assert [task.id for task in person.tasks] == [board.unassigned]
        with pytest.raises(InvalidCursor):
            list_tasks_page.execute(
                board.workspace_id,
                board.board_id,
                compact=True,
                cursor=first.next_cursor,
                task_filter=TaskFilter(q="stop"),
            )
        with pytest.raises(PersonNotInWorkspace):
            list_tasks_page.execute(
                board.workspace_id,
                board.board_id,
                limit=10,
                task_filter=TaskFilter(assignee_person_id=a_person().id),
            )

    def test_every_filter_on_takes_the_same_queries_for_3_and_30_tasks(
        self, django_assert_num_queries: Callable[..., AbstractContextManager[object]]
    ) -> None:
        board = filter_board()
        every = TaskFilter(board.dev, AgentStatus.WORKING, waiting=False, stalled=True, q="stall")
        with CaptureQueriesContext(connection) as few_queries:
            few = list_tasks_page.execute(
                board.workspace_id, board.board_id, limit=50, task_filter=every
            )
        added = more_stalled(board, 27)

        with django_assert_num_queries(len(few_queries)):
            many = list_tasks_page.execute(
                board.workspace_id, board.board_id, limit=50, task_filter=every
            )

        assert [task.id for task in few.tasks] == [board.stalled]
        assert [task.id for task in many.tasks] == [board.stalled, *added]


@pytest.mark.integration
@pytest.mark.django_db
class TestFieldFilter:
    def test_pages_stay_full_and_the_cursor_keeps_the_field_filter(self) -> None:
        board = field_board()
        empty_pr = {"pr": {"is": "empty"}}

        first = list_tasks_page.execute(
            board.workspace_id, board.board_id, limit=2, field_filter=empty_pr
        )
        assert first.next_cursor is not None
        # The same filter, written another way, keeps the cursor valid.
        second = list_tasks_page.execute(
            board.workspace_id,
            board.board_id,
            limit=2,
            cursor=first.next_cursor,
            field_filter={"pr": {"is": "empty"}},
        )

        assert [t.id for t in first.tasks] == [board.low, board.blank]
        assert [t.id for t in second.tasks] == [board.archived_field]
        assert second.next_cursor is None
        for other in (None, {"pr": {"is": "set"}}):
            with pytest.raises(InvalidCursor):
                list_tasks_page.execute(
                    board.workspace_id,
                    board.board_id,
                    limit=2,
                    cursor=first.next_cursor,
                    field_filter=other,
                )

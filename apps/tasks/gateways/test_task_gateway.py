from typing import TYPE_CHECKING

import pytest
from django.db import IntegrityError, connection, transaction

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.field_filters import TaskIds
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import activity_gateway, approval_gateway, task_gateway

if TYPE_CHECKING:
    from apps.boards.models import Column
    from apps.tasks.models import Task


def _create(column: "Column", title: str, description: str, position: int) -> "Task":
    key = f"T{task_gateway.count_column_tasks(column.id) + 1}-{column.id}"
    return task_gateway.create_task(
        column.id, title, description, position, board_id=column.board_id, key=key
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskPositions:
    def test_next_position_is_zero_in_an_empty_column(self) -> None:
        assert task_gateway.next_position(ColumnFactory.create().id) == 0

    def test_next_position_follows_the_last_task(self) -> None:
        column = ColumnFactory.create()
        _create(column, "A", "", 0)
        _create(column, "B", "", 4)

        assert task_gateway.next_position(column.id) == 5

    def test_allows_a_transient_duplicate_but_not_at_the_check(self) -> None:
        # The constraint is deferred: a move may shift positions through a
        # duplicate, and Postgres checks at commit. The test transaction never
        # commits, so the check is forced with SET CONSTRAINTS.
        column = ColumnFactory.create()

        with pytest.raises(IntegrityError), transaction.atomic():
            _create(column, "A", "", 0)
            _create(column, "B", "", 0)
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


@pytest.mark.integration
@pytest.mark.django_db
class TestListTasks:
    def test_orders_by_column_position_not_column_id(self) -> None:
        # Columns can be reordered (#13), so the older column may sit right.
        right = ColumnFactory.create(position=1)
        left = ColumnFactory.create(board=right.board, position=0)
        _create(right, "Right", "", 0)
        _create(left, "Left 2", "", 1)
        _create(left, "Left 1", "", 0)

        tasks = task_gateway.list_tasks(right.board_id)

        assert [t.title for t in tasks] == ["Left 1", "Left 2", "Right"]


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateFields:
    def test_writes_only_the_given_fields(self) -> None:
        task = _create(ColumnFactory.create(), "Spec", "Notes", 0)

        task_gateway.update_fields(task.pk, {"title": "Spec v2"})

        stored = task_gateway.get_task(task.pk)
        assert (stored.title, stored.description) == ("Spec v2", "Notes")

    def test_no_changes_write_nothing(self) -> None:
        task = _create(ColumnFactory.create(), "Spec", "Notes", 0)

        task_gateway.update_fields(task.pk, {})

        stored = task_gateway.get_task(task.pk)
        assert (stored.title, stored.description) == ("Spec", "Notes")


@pytest.mark.integration
@pytest.mark.django_db
class TestAppendColumnTasks:
    def test_moves_every_task_to_the_bottom_of_the_target_in_order(self) -> None:
        source = ColumnFactory.create()
        target = ColumnFactory.create(board=source.board)
        _create(target, "Kept", "", 0)
        b = _create(source, "B", "", 1)
        a = _create(source, "A", "", 0)

        moved = task_gateway.append_column_tasks(source.id, target.id)

        assert moved == [a.id, b.id]
        assert [(t.title, t.position) for t in task_gateway.list_column_tasks(target.id)] == [
            ("Kept", 0),
            ("A", 1),
            ("B", 2),
        ]
        assert task_gateway.count_column_tasks(source.id) == 0


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasks:
    def test_lock_tasks_returns_only_the_workspaces_tasks_with_their_columns(self) -> None:
        mine = TaskFactory.create()
        workspace_id = mine.column.board.workspace_id
        theirs = TaskFactory.create()

        with transaction.atomic():
            locked = task_gateway.lock_tasks(workspace_id, [mine.pk, theirs.pk, 999_999])

        assert list(locked) == [mine.pk]
        assert locked[mine.pk].column.board_id == mine.column.board_id

    def test_has_subtasks_counts_archived_ones(self) -> None:
        family = a_family()
        assert task_gateway.has_subtasks(family.parent.pk) is False

        family.subtask("K54.1", family.done, archived=True)

        assert task_gateway.has_subtasks(family.parent.pk) is True

    def test_set_parent_links_and_unlinks(self) -> None:
        family = a_family()
        child = TaskFactory.create(column=family.todo)

        task_gateway.set_parent(child.pk, family.parent.pk)
        linked = task_gateway.get_task(child.pk).parent_id
        task_gateway.set_parent(child.pk, None)

        assert (linked, task_gateway.get_task(child.pk).parent_id) == (family.parent.pk, None)

    def test_lists_a_parents_and_a_boards_subtasks_in_creation_order(self) -> None:
        family = a_family()
        first = family.subtask("K54.1", family.done, archived=True)
        second = family.subtask("K54.2", family.todo)
        other_board = a_family()
        other_board.subtask("K60.1", other_board.todo)

        assert [t.pk for t in task_gateway.list_subtasks(family.parent.pk)] == [first.pk, second.pk]
        assert [t.pk for t in task_gateway.list_board_subtasks(family.board_id)] == [
            first.pk,
            second.pk,
        ]

    def test_waiting_task_ids_are_those_with_an_open_request(self) -> None:
        family = a_family()
        waiting = family.subtask("K54.1", family.doing)
        idle = family.subtask("K54.2", family.doing)
        family.wait_on(waiting)

        assert approval_gateway.waiting_task_ids([waiting.pk, idle.pk]) == {waiting.pk}


@pytest.mark.integration
@pytest.mark.django_db
class TestCounters:
    def test_take_child_number_counts_up_from_one(self) -> None:
        task = TaskFactory.create()

        numbers = [task_gateway.take_child_number(task.pk) for _ in range(3)]

        assert numbers == [1, 2, 3]
        assert task_gateway.get_task(task.pk).next_child_number == 4

    def test_a_task_on_a_board_other_than_its_columns_is_refused(self) -> None:
        column = ColumnFactory.create()
        other = ColumnFactory.create()

        with pytest.raises(IntegrityError, match="task_board_is_its_columns"):
            task_gateway.create_task(column.id, "A", "", 0, board_id=other.board_id, key="X1")

    def test_two_tasks_of_one_board_cannot_share_a_key(self) -> None:
        column = ColumnFactory.create()
        _create(column, "A", "", 0)

        with pytest.raises(IntegrityError, match="unique_task_key_per_board"):
            task_gateway.create_task(
                column.id, "B", "", 1, board_id=column.board_id, key=f"T1-{column.id}"
            )

    def test_two_boards_may_each_have_the_same_key(self) -> None:
        tasks = [
            task_gateway.create_task(c.id, "A", "", 0, board_id=c.board_id, key="K1")
            for c in (ColumnFactory.create(), ColumnFactory.create())
        ]

        assert [t.key for t in tasks] == ["K1", "K1"]


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardWatch:
    def test_reads_each_card_with_its_newest_entry_and_open_approval(self) -> None:
        column = ColumnFactory.create()
        quiet = _create(column, "Quiet", "", 0)
        asked = _create(column, "Asked", "", 1)
        archived = _create(column, "Gone", "", 2)
        task_gateway.archive_task(archived.id)
        agent = AgentFactory.create(workspace=column.board.workspace)
        activity_gateway.record(asked.id, ActivityKind.COMMENT, Actor.agent(agent.id))
        entry = activity_gateway.record(asked.id, ActivityKind.MOVED, None)
        approval_gateway.create_request(asked.id, agent.id, "Ship?", "Approve")

        assert task_gateway.board_watch(column.board_id) == [
            (quiet.id, quiet.key, "Quiet", column.id, None, None, None, False),
            (asked.id, asked.key, "Asked", column.id, entry.created_at, "system", "moved", True),
        ]


@pytest.mark.integration
@pytest.mark.django_db
class TestBatchReads:
    def test_find_board_ids_maps_only_the_workspaces_tasks(self) -> None:
        mine = TaskFactory.create()
        workspace_id = mine.column.board.workspace_id
        other_board = TaskFactory.create(column__board__workspace_id=workspace_id)
        theirs = TaskFactory.create()

        found = task_gateway.find_board_ids(
            workspace_id, [mine.pk, other_board.pk, theirs.pk, 999_999]
        )

        assert found == {
            mine.pk: mine.column.board_id,
            other_board.pk: other_board.column.board_id,
        }

    def test_get_tasks_keeps_the_order_given_with_columns_loaded(self) -> None:
        first = TaskFactory.create()
        second = TaskFactory.create(column=first.column)

        tasks = task_gateway.get_tasks([second.pk, first.pk])

        assert [task.pk for task in tasks] == [second.pk, first.pk]
        assert tasks[0].column.name == first.column.name


@pytest.mark.integration
@pytest.mark.django_db
class TestTaskIdsFilter:
    def test_keeps_only_or_all_but_the_ids_in_every_list(self) -> None:
        column = ColumnFactory.create()
        a, b, c = (_create(column, title, "", n) for n, title in enumerate("ABC"))
        only = TaskIds(frozenset({a.pk, c.pk}), exclude=False)
        all_but = TaskIds(frozenset({a.pk}), exclude=True)

        for task_ids, expected in [(only, [a.pk, c.pk]), (all_but, [b.pk, c.pk])]:
            assert [t.pk for t in task_gateway.list_tasks(column.board_id, task_ids=task_ids)] == (
                expected
            )
            assert [
                t.pk for t in task_gateway.list_column_tasks(column.id, task_ids=task_ids)
            ] == expected
            page = task_gateway.list_tasks_after(
                column.board_id, None, False, 0, 10, compact=True, task_ids=task_ids
            )
            assert [t.pk for t in page] == expected


@pytest.mark.integration
@pytest.mark.django_db
class TestInProgress:
    def test_the_cards_not_archived_outside_the_edge_columns(self) -> None:
        todo = ColumnFactory.create()
        doing = ColumnFactory.create(board=todo.board)
        done = ColumnFactory.create(board=todo.board)
        TaskFactory.create(column=todo)
        working = TaskFactory.create(column=doing)
        archived = TaskFactory.create(column=doing)
        task_gateway.archive_task(archived.pk)
        TaskFactory.create(column=done)
        elsewhere = TaskFactory.create()

        rows = task_gateway.in_progress([todo.board_id], {todo.pk, done.pk})

        assert rows == [(working.pk, todo.board_id)]
        assert elsewhere.board_id != todo.board_id

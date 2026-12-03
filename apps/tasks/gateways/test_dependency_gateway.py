import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from pytest_django import DjangoAssertNumQueries

from apps.boards.factories import ColumnFactory
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import dependency_gateway
from apps.tasks.models import Task, TaskDependency


def _board_task(task: Task, title: str = "Other") -> Task:
    return TaskFactory.create(title=title, column=task.column)


def _advisory_locks_held() -> list[int]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT objid FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
        )
        return [row[0] for row in cursor.fetchall()]


@pytest.mark.integration
@pytest.mark.django_db
class TestDependencyGateway:
    def test_adds_lists_and_removes_in_the_order_added(self) -> None:
        task = TaskFactory.create()
        first, second, third = (_board_task(task, t) for t in ("A", "B", "C"))

        dependency_gateway.add(task.pk, [second.pk, first.pk, third.pk])
        dependency_gateway.remove(task.pk, [first.pk])

        assert dependency_gateway.list_ids(task.pk) == [second.pk, third.pk]
        assert [t.pk for t in dependency_gateway.list_dependencies(task.pk)] == [
            second.pk,
            third.pk,
        ]

    def test_dependencies_come_with_their_column(self) -> None:
        task = TaskFactory.create()
        other = TaskFactory.create(column=ColumnFactory.create(board=task.board, name="Doing"))
        dependency_gateway.add(task.pk, [other.pk])

        [row] = dependency_gateway.list_dependencies(task.pk)

        assert row.column.name == "Doing"

    def test_board_edges_map_each_task_to_what_it_depends_on(self) -> None:
        task = TaskFactory.create()
        a, b = _board_task(task, "A"), _board_task(task, "B")
        elsewhere = TaskFactory.create()
        elsewhere_dependency = TaskFactory.create(column=elsewhere.column)
        dependency_gateway.add(task.pk, [a.pk, b.pk])
        dependency_gateway.add(a.pk, [b.pk])
        dependency_gateway.add(elsewhere.pk, [elsewhere_dependency.pk])

        assert dependency_gateway.board_edges(task.board_id) == {
            task.pk: {a.pk, b.pk},
            a.pk: {b.pk},
        }

    def test_lists_the_boards_dependencies_with_their_column_in_one_query(
        self, django_assert_num_queries: DjangoAssertNumQueries
    ) -> None:
        task = TaskFactory.create()
        doing = ColumnFactory.create(board=task.board, name="Doing")
        a, b = _board_task(task, "A"), TaskFactory.create(title="B", column=doing)
        elsewhere = TaskFactory.create()
        dependency_gateway.add(task.pk, [b.pk, a.pk])
        dependency_gateway.add(a.pk, [b.pk])
        dependency_gateway.add(elsewhere.pk, [TaskFactory.create(column=elsewhere.column).pk])

        with django_assert_num_queries(1):
            rows = [
                (row.task_id, row.depends_on.key, row.depends_on.column.name)
                for row in dependency_gateway.list_for_board(task.board_id)
            ]

        assert rows == [
            (task.pk, b.key, "Doing"),
            (task.pk, a.key, task.column.name),
            (a.pk, b.key, "Doing"),
        ]

    def test_dependents_leave_out_archived_tasks(self) -> None:
        task = TaskFactory.create()
        waiting = _board_task(task, "Waiting")
        archived = TaskFactory.create(column=task.column, archived_at=timezone.now(), position=None)
        dependency_gateway.add(waiting.pk, [task.pk])
        dependency_gateway.add(archived.pk, [task.pk])

        assert [t.pk for t in dependency_gateway.list_dependents(task.pk)] == [waiting.pk]

    def test_the_database_refuses_a_task_depending_on_itself(self) -> None:
        task = TaskFactory.create()

        with pytest.raises(IntegrityError), transaction.atomic():
            dependency_gateway.add(task.pk, [task.pk])

        assert TaskDependency.objects.count() == 0

    def test_locks_the_board_until_the_transaction_ends(self) -> None:
        task = TaskFactory.create()

        with transaction.atomic():
            dependency_gateway.lock_board(task.board_id)
            held = _advisory_locks_held()

        with connection.cursor() as cursor:
            cursor.execute("SELECT hashtext(%s)", [f"task_dependencies:{task.board_id}"])
            [key] = cursor.fetchone()
        assert held == [key & 0xFFFFFFFF]

from collections.abc import Callable
from contextlib import AbstractContextManager

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.boards.domain.exceptions import BoardNotFound
from apps.tasks._subtask_helpers import a_family
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import list_task_blocked_by, set_task_dependencies
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestListTaskBlockedBy:
    def test_each_blocked_task_names_the_keys_not_done_yet(self) -> None:
        family = a_family()
        building = TaskFactory.create(key="K230", column=family.doing)
        testing = TaskFactory.create(key="K231", column=family.todo)
        shipped = TaskFactory.create(key="K229", column=family.done)
        ready = TaskFactory.create(key="K232", column=family.todo)
        set_task_dependencies.execute(
            family.workspace_id,
            family.parent.pk,
            [testing.pk, shipped.pk, building.pk],
            actor=a_person(),
        )
        set_task_dependencies.execute(family.workspace_id, ready.pk, [shipped.pk], actor=a_person())

        blocked = list_task_blocked_by.execute(family.workspace_id, family.board_id)

        assert blocked == {family.parent.pk: ("K231", "K230")}

    def test_takes_the_same_queries_for_1_and_10_blocked_tasks(
        self, django_assert_num_queries: Callable[..., AbstractContextManager[object]]
    ) -> None:
        family = a_family()
        building = TaskFactory.create(column=family.doing)
        set_task_dependencies.execute(
            family.workspace_id, family.parent.pk, [building.pk], actor=a_person()
        )
        with CaptureQueriesContext(connection) as few:
            list_task_blocked_by.execute(family.workspace_id, family.board_id)
        for _ in range(9):
            task = TaskFactory.create(column=family.todo)
            set_task_dependencies.execute(
                family.workspace_id, task.pk, [building.pk], actor=a_person()
            )

        with django_assert_num_queries(len(few)):
            blocked = list_task_blocked_by.execute(family.workspace_id, family.board_id)

        assert len(blocked) == 10

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        family = a_family()

        with pytest.raises(BoardNotFound):
            list_task_blocked_by.execute(WorkspaceFactory.create().id, family.board_id)

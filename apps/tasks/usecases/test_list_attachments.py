from typing import TYPE_CHECKING

import pytest

from apps.tasks._attachment_helpers import attach, board_agent, workspace_of
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import list_attachments, remove_attachment
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.tasks.models import Task


@pytest.fixture
def task(db: None) -> "Task":
    return TaskFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
class TestListAttachments:
    def test_the_tasks_attachments_oldest_first_without_the_removed(self, task: "Task") -> None:
        coder = board_agent(task)
        first = attach(task, "a.png", actor=coder)
        gone = attach(task, "b.png", actor=coder)
        last = attach(task, "c.txt", b"hello", actor=coder)
        attach(TaskFactory.create(column=task.column))
        remove_attachment.execute(workspace_of(task), gone.id, actor=coder)

        listed = list_attachments.execute(workspace_of(task), task.id)

        assert [(a.id, a.filename) for a in listed] == [(first.id, "a.png"), (last.id, "c.txt")]

    def test_a_task_of_another_workspace_is_not_found(self, task: "Task") -> None:
        attach(task)

        with pytest.raises(TaskNotFound):
            list_attachments.execute(WorkspaceFactory.create().id, task.id)

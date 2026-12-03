"""Test helper: a parent task with subtasks across a board's columns (K54)."""

from dataclasses import dataclass

from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.models import Column
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import approval_gateway
from apps.tasks.models import Task


@dataclass(frozen=True)
class Family:
    """A board To do → Doing → Pronto with the parent "K54" in To do."""

    workspace_id: int
    board_id: int
    todo: Column
    doing: Column
    done: Column
    parent: Task

    def subtask(self, title: str, column: Column, *, archived: bool = False) -> Task:
        # The key create_task would give it (K68): K54.1, K54.2, ...
        key = f"K54.{Task.objects.filter(parent=self.parent).count() + 1}"
        if archived:
            return TaskFactory.create(
                title=title,
                key=key,
                column=column,
                parent=self.parent,
                archived_at=timezone.now(),
                position=None,
            )
        return TaskFactory.create(title=title, key=key, column=column, parent=self.parent)

    def wait_on(self, task: Task) -> None:
        """Give the task an open approval request. Through the gateway, so
        gateway tests can use this helper too (layers)."""
        agent = AgentFactory.create(workspace_id=self.workspace_id)
        approval_gateway.create_request(task.pk, agent.pk, "Ship it?", "Ship")


def a_family() -> Family:
    board = BoardFactory.create()
    todo = ColumnFactory.create(board=board, name="To do", position=0)
    doing = ColumnFactory.create(board=board, name="Doing", position=1)
    done = ColumnFactory.create(board=board, name="Pronto", position=2)
    parent = TaskFactory.create(title="K54", key="K54", column=todo)
    return Family(board.workspace_id, board.pk, todo, doing, done, parent)

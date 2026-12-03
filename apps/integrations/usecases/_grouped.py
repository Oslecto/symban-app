"""Shared by the use cases that apply a delivery (K134.3, K136.2): the
state the group's task is in, as "Group by" decides from it."""

from typing import TYPE_CHECKING

from apps.boards.gateways import column_gateway
from apps.integrations.domain.grouping import GroupedTask, grouped_task

if TYPE_CHECKING:
    from apps.integrations.models import Integration
    from apps.tasks.models import Task


def closing_column_id(integration: "Integration") -> int:
    """Where `close` moves the group's task: its closing column, else the
    board's last one."""
    return integration.close_column_id or last_column_id(integration.board_id)


def last_column_id(board_id: int) -> int:
    # A board always has a column (removing the last one is refused).
    return column_gateway.list_columns(board_id)[-1].pk


def task_state(integration: "Integration", task: "Task | None") -> GroupedTask:
    """A task in the closing column, or the board's last one, is closed."""
    closed_in = (closing_column_id(integration), last_column_id(integration.board_id))
    return grouped_task(
        found=task is not None,
        archived=task is not None and task.archived_at is not None,
        closed=task is not None and task.column_id in closed_in,
    )

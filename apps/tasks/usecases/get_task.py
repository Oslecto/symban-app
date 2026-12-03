from typing import TYPE_CHECKING

from django.utils import timezone

from apps.tasks.domain.cards import WaitingRequest, with_activity
from apps.tasks.domain.details import TaskDetail
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.subtasks import progress
from apps.tasks.gateways import (
    activity_gateway,
    approval_gateway,
    assignee_gateway,
    task_gateway,
)
from apps.tasks.usecases._assignees import card_assignee
from apps.tasks.usecases._dependencies import task_blocks, task_dependencies
from apps.tasks.usecases._subtasks import last_column, parent_ref, task_subtasks
from apps.tasks.usecases._tags import task_tags
from apps.tasks.usecases._waiting import recipients, waiting_request
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest


@user_action("get_task")
def execute(workspace_id: int, task_id: int) -> TaskDetail:
    """One task of the caller's workspace in full: its board and column, its
    assignees (agents with their status), its open approval request, and
    its parent or its subtasks with their progress (K54), and its last
    activity with whether its working agent looks stuck (K70), and what
    it depends on and which tasks depend on it (K212).
    Raises TaskNotFound for a task that does not exist and, with the same
    message, for one of another workspace, so ids outside the workspace
    cannot be probed. Read-only, so it takes no actor.

    Shared by the task modal and the MCP `get_task` tool (#15). The
    timeline is list_activity, which both read next to it.
    """
    task = task_gateway.find_task(workspace_id, task_id)
    if task is None:
        raise TaskNotFound()
    request = approval_gateway.find_open(task.pk)
    done_column = last_column(task.column.board_id)
    last_activity_at = activity_gateway.last_activity_at(task.pk)
    assignees, idle = with_activity(
        tuple(card_assignee(row) for row in assignee_gateway.list_for_task(task.pk)),
        last_activity_at,
        timezone.now(),
    )
    return TaskDetail(
        id=task.pk,
        key=task.key,
        board_id=task.column.board_id,
        column_id=task.column_id,
        column_name=task.column.name,
        position=task.position,
        title=task.title,
        description=task.description,
        assignees=assignees,
        waiting=_waiting(workspace_id, request),
        archived=task.archived_at is not None,
        tags=task_tags(task.pk),
        parent=parent_ref(task),
        subtasks=task_subtasks(task),
        parent_progress=None if task.parent is None else progress(task_subtasks(task.parent)),
        done=task.column_id == done_column.pk,
        done_column_id=done_column.pk,
        done_column_name=done_column.name,
        last_activity_at=last_activity_at,
        idle=idle,
        depends_on=task_dependencies(task),
        blocks=task_blocks(task.pk),
    )


def _waiting(workspace_id: int, request: "ApprovalRequest | None") -> WaitingRequest | None:
    if request is None:
        return None
    return waiting_request(request, to=recipients(workspace_id, [request]).get(request.pk))

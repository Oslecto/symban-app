from typing import TYPE_CHECKING

from django.utils import timezone

from apps.tasks.domain.cards import TaskCard, WaitingRequest, with_activity
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.field_chips import card_chips
from apps.tasks.gateways import (
    activity_gateway,
    approval_gateway,
    assignee_gateway,
    attachment_gateway,
    field_value_gateway,
    task_gateway,
)
from apps.tasks.usecases._assignees import card_assignee
from apps.tasks.usecases._dependencies import task_dependencies
from apps.tasks.usecases._subtasks import last_column, task_subtasks
from apps.tasks.usecases._tags import task_tags
from apps.tasks.usecases._unanswered import card_unanswered
from apps.tasks.usecases._waiting import recipients, waiting_request
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import ApprovalRequest


@user_action("get_task")
def execute(workspace_id: int, task_id: int) -> TaskCard:
    """One task of the workspace as the card draws it, with its assignees
    its open approval request, its parent or its subtasks (K54), its labels
    (K158), what it depends on (K212.3), its card field chips (K257.4) and its last activity with whether its working agent looks stuck
    (K70) or the card waits for an agent's reply (K346).
    Raises TaskNotFound for a task outside the workspace. Read-only, so it
    takes no actor.
    """
    task = task_gateway.find_task(workspace_id, task_id)
    if task is None:
        raise TaskNotFound()
    newest = activity_gateway.newest_entry(task.pk) or (None, None, None)
    last_activity_at = newest[0]
    now = timezone.now()
    assignees, idle = with_activity(
        tuple(card_assignee(row) for row in assignee_gateway.list_for_task(task.pk)),
        last_activity_at,
        now,
    )
    request = approval_gateway.find_open(task.pk)
    done_column = last_column(task.column.board_id)
    done = task.column_id == done_column.pk
    values = field_value_gateway.card_face_values(task.column.board_id, task_id=task.pk)
    return TaskCard(
        id=task.pk,
        key=task.key,
        column_id=task.column_id,
        title=task.title,
        assignees=assignees,
        waiting=_waiting(workspace_id, request),
        parent_id=task.parent_id,
        subtasks=task_subtasks(task),
        parent_title="" if task.parent is None else task.parent.title,
        parent_key="" if task.parent is None else task.parent.key,
        parent_on_board=task.parent is not None and task.parent.archived_at is None,
        done=done,
        done_column_id=done_column.pk,
        done_column_name=done_column.name,
        last_activity_at=last_activity_at,
        idle=idle,
        attachment_count=attachment_gateway.count_for_task(task.pk),
        tags=task_tags(task.pk),
        depends_on=task_dependencies(task),
        chips=card_chips(values.get(task.pk, ()), timezone.localdate(now)),
        unanswered=card_unanswered(
            task.pk,
            assignees,
            newest,
            done=done,
            has_request=request is not None,
            stalled=idle is not None,
            now=now,
        ),
    )


def _waiting(workspace_id: int, request: "ApprovalRequest | None") -> WaitingRequest | None:
    if request is None:
        return None
    return waiting_request(request, to=recipients(workspace_id, [request]).get(request.pk))

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.gateways import activity_gateway, assignee_gateway, task_gateway
from apps.tasks.usecases._assignees import assignee_payload
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action


@user_action("unassign_task")
def execute(workspace_id: int, task_id: int, assignee: Actor, *, actor: Actor) -> None:
    """Remove a person or an agent from a task, as `actor`. An agent's
    status on the task goes with it (K1.3). Idempotent: removing someone
    not assigned changes nothing and writes no "unassigned" timeline entry
    (#9) and publishes no `task.unassigned` event (K31.5.2).

    Raises TaskNotFound.
    """
    with transaction.atomic():
        task = task_gateway.find_task(workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, task.column.board_id)
        row = assignee_gateway.find_assignee(task_id, assignee)
        if row is None:
            return
        assignee_gateway.remove_assignee(task_id, assignee)
        unassigned = activity_gateway.record(
            task_id, ActivityKind.UNASSIGNED, actor, payload=assignee_payload(row)
        )
        publish_task_event.execute(
            actor, DispatchEvent.TASK_UNASSIGNED, task_id, activity=activity_entry(unassigned)
        )
        task_changed(task_id)

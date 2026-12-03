from apps.tasks.domain.activity import activity_limit
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.timeline import ActivityEntry
from apps.tasks.gateways import activity_gateway, task_gateway
from apps.tasks.usecases._mentions import named_entries
from apps.tasks.usecases._status_via import with_status_via
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action


@user_action("list_activity")
def execute(workspace_id: int, task_id: int, limit: int | None = None) -> list[ActivityEntry]:
    """The task's timeline (#9, #19): its newest `limit` entries (200 when
    None, never more), oldest first, each with who wrote it. Read-only, so
    it takes no actor.

    Shared by the task modal and the MCP `list_activity` and `get_task`
    tools. Each mention an entry recorded (K115) carries its current name
    (None for one that names nobody now), so agents need no extra lookup.
    A status change says whose connection it came through (`via`, K240.2),
    for the modal; the MCP entry shape leaves it out.

    Raises InvalidActivityLimit below 1, or TaskNotFound (also for a task
    of another workspace).
    """
    count = activity_limit(limit)
    if task_gateway.find_task(workspace_id, task_id) is None:
        raise TaskNotFound()
    entries = [activity_entry(row) for row in activity_gateway.list_newest(task_id, count)]
    return with_status_via(workspace_id, named_entries(workspace_id, entries))

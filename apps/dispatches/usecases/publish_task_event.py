from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent, event_id
from apps.dispatches.domain.payloads import McpHint, WorkspaceEvent
from apps.dispatches.usecases import dispatch_to_workspace
from apps.dispatches.usecases._routing import manager_webhook
from apps.dispatches.usecases._snapshots import workspace_id_of
from apps.tasks.domain.timeline import ActivityEntry, entry_json


def execute(
    actor: Actor,
    event: DispatchEvent,
    task_id: int,
    *,
    activity: ActivityEntry,
    hint: McpHint | None = None,
) -> None:
    """Tell the workspace's manager about a committed task change (K31.5.2):
    a comment, a status, an edit... `activity` is the change's own timeline
    entry, so the event_id derives from it and its text travels as written.

    Only an enabled workspace webhook gets it (payload version 2), never an
    agent's own webhook: agents were never woken by these events, and with
    the workspace webhook off nothing is sent. Nothing either when the
    manager is the actor. Call it inside the triggering use case's
    transaction, only when the change happened, so a replay of the action
    publishes nothing.

    Raises TaskNotFound.
    """
    subscription = manager_webhook(workspace_id_of(task_id), actor)
    if subscription is None:
        return
    dispatch_to_workspace.execute(
        subscription.pk,
        WorkspaceEvent(
            event=event,
            event_id=event_id(event, activity.id),
            task_id=task_id,
            activity=entry_json(activity),
            hint=hint,
        ),
    )

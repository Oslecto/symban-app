from apps.agents.domain.actors import Actor
from apps.agents.gateways import agent_gateway
from apps.dispatches.domain.events import WAKE_UP_EVENTS, DispatchEvent, event_id
from apps.dispatches.domain.payloads import McpHint, WorkspaceEvent
from apps.dispatches.domain.triggers import agents_to_trigger, manager_is_actor
from apps.dispatches.gateways import workspace_webhook_gateway
from apps.dispatches.usecases import dispatch_to_agent, dispatch_to_workspace
from apps.dispatches.usecases._snapshots import board_is_archived, workspace_id_of
from apps.tasks.domain.timeline import ActivityEntry, entry_json


def execute(
    actor: Actor,
    event: DispatchEvent,
    task_id: int,
    agent_ids: list[int],
    hint: McpHint | None = None,
    *,
    activity: ActivityEntry,
) -> None:
    """Tell the agents an action wakes up (#27), never the actor itself.
    Call it inside the triggering use case's transaction, only when the
    action really changed something (a new assignment, a task entering a
    trigger column), so a replay of the action dispatches nothing.

    Routing (K31.5.1): while the workspace has its webhook enabled, the
    event goes there once (payload version 2) for the manager agent to
    route, and no agent gets a direct delivery; when the manager is the
    actor, nothing is sent (it would only echo its own action). Otherwise
    each woken agent with a webhook gets a direct delivery (version 1); an
    agent without one is skipped, since it reads its work over MCP and a
    delivery that could only fail would put it in error on the task.

    `activity` is the action's own timeline entry ("moved", "assigned",
    "approved"...), sent in the payload so the receiver knows what happened
    and who did it. The dispatch adds no second entry: it shows in the
    task's Webhook section.

    Only for WAKE_UP_EVENTS: any other event goes through
    publish_task_event or publish_change, which never wake agents directly.

    A task of an archived board wakes nobody, on either route (K157.3).
    """
    assert event in WAKE_UP_EVENTS, f"{event} is not a wake-up event."
    if board_is_archived(task_id):
        return
    # An archived agent is never woken (K109).
    targets = [a for a in agents_to_trigger(actor, agent_ids) if _is_active(a)]
    subscription = workspace_webhook_gateway.find_enabled(workspace_id_of(task_id))
    if subscription is None:
        for agent_id in targets:
            if _has_webhook(agent_id):
                dispatch_to_agent.execute(agent_id, event, task_id, hint, entry_json(activity))
    elif not manager_is_actor(actor, subscription.manager_agent_id):
        dispatch_to_workspace.execute(
            subscription.pk,
            WorkspaceEvent(
                event=event,
                event_id=event_id(event, activity.id),
                task_id=task_id,
                activity=entry_json(activity),
                target_agent_ids=tuple(targets),
                hint=hint,
            ),
        )


def _is_active(agent_id: int) -> bool:
    agent = agent_gateway.find_agent(agent_id)
    return agent is not None and agent.archived_at is None


def _has_webhook(agent_id: int) -> bool:
    agent = agent_gateway.find_agent(agent_id)
    return agent is not None and bool(agent.webhook_url and agent.webhook_secret)

from apps.dispatches.domain.summaries import AgentDelivery
from apps.dispatches.gateways import delivery_gateway
from apps.dispatches.usecases._summaries import summarize
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.gateways import task_gateway
from core.user_action import user_action


@user_action("get_task")
def execute(workspace_id: int, task_id: int) -> list[AgentDelivery]:
    """The newest webhook delivery of each agent on a task of the caller's
    workspace, by agent name: what the task modal's Webhook section shows
    and the MCP `get_task` tool returns (#15). Agents never dispatched to
    for this task are absent. Read-only.

    Raises TaskNotFound for a task outside the workspace.
    """
    if task_gateway.find_board_id(workspace_id, task_id) is None:
        raise TaskNotFound()
    return [
        AgentDelivery(agent_id=row.agent_id, agent_name=row.agent.name, delivery=summarize(row))
        for row in delivery_gateway.latest_per_agent_on_task(task_id)
    ]

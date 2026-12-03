from apps.dispatches.domain.summaries import DeliverySummary
from apps.dispatches.gateways import delivery_gateway
from apps.dispatches.usecases._summaries import summarize
from core.user_action import user_action


@user_action("list_deliveries")
def execute(workspace_id: int) -> dict[int, DeliverySummary]:
    """The newest delivery of each agent of the workspace, by agent id, for
    the agents page. Read-only. Agents never dispatched to are absent.

    Agents get the same information, for themselves, from list_deliveries.
    """
    return {row.agent_id: summarize(row) for row in delivery_gateway.latest_per_agent(workspace_id)}

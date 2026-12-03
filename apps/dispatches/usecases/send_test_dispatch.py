import uuid

from django.db import transaction

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.gateways import agent_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.exceptions import NoWebhookUrl
from apps.dispatches.usecases import dispatch_to_agent
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, agent_id: int) -> uuid.UUID:
    """Queue a `test` dispatch to the agent's webhook ("Send test" on the
    agents page). It goes through the same signing, retries and delivery
    log as real work, so the page's last-delivery line shows the result.

    Not idempotent by design: every click is a new dispatch_id (a person
    asking again means a new test). Agents never call it: they cannot
    change webhook settings (ADR-001, Exceptions), so testing them is the
    person's job.

    Raises AgentNotFound or NoWebhookUrl.
    """
    with transaction.atomic():
        agent = agent_gateway.lock_agent(workspace_id, agent_id)
        if agent is None:
            raise AgentNotFound()
        if not agent.webhook_url:
            raise NoWebhookUrl()
        return dispatch_to_agent.execute(agent_id, DispatchEvent.TEST, None)

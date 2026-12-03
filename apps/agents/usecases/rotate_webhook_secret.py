import secrets

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.domain.webhooks import issue_webhook_secret
from apps.agents.gateways import agent_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, agent_id: int, *, actor: Actor | None = None) -> str:
    """Replace the agent's webhook signing secret and return the new one,
    shown to the person once. Deliveries signed from now on use it, so the
    agent must be updated with it. It changes no task, so it writes no
    timeline entry; an audit entry is #100. It is published as
    `agent.webhook_secret_rotated` to the workspace webhook (K31.5.2),
    naming `actor` and never the secret.

    Raises AgentNotFound.
    """
    secret = issue_webhook_secret(secrets.token_urlsafe(32))
    with transaction.atomic():
        agent = agent_gateway.lock_agent(workspace_id, agent_id)
        if agent is None:
            raise AgentNotFound()
        agent_gateway.set_webhook_secret(agent_id, secret)
        publish_change.execute(
            actor,
            DispatchEvent.AGENT_WEBHOOK_SECRET_ROTATED,
            workspace_id,
            Subject(kind=SubjectKind.AGENT, id=agent_id, name=agent.name),
            revision=agent_gateway.bump_revision(agent_id),
            details={"has_url": bool(agent.webhook_url)},
            hint=McpHint(tool="list_agents", arguments={}),
        )
    return secret

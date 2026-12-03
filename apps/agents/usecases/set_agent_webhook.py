import secrets

from django.db import transaction
from django.views.decorators.debug import sensitive_variables

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.domain.webhooks import (
    issue_webhook_secret,
    normalize_webhook_authorization,
    webhook_settings_change,
)
from apps.agents.gateways import agent_gateway
from apps.agents.usecases import resolve_webhook_address
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from core.user_action import user_action


@user_action(ui_only=True)
# Every local here and in each frame below (gateway arguments, ORM query
# params) is masked in error reports: the Authorization value is copied into
# several of them. Django honours only the innermost decorator's list, so a
# narrower list here would unmask what the view masks. Like the view's, this
# masks only with DEBUG off.
@sensitive_variables()
def execute(
    workspace_id: int,
    agent_id: int,
    url: str,
    authorization: str | None = None,
    *,
    actor: Actor | None = None,
) -> str | None:
    """Set where the agent's dispatches are POSTed (#26); blank removes it.

    The first URL also issues the signing secret, returned so the page can
    show it once; later changes keep it and return None. Mirror state: a
    replay leaves the same URL. It changes no task, so it writes no timeline
    entry; the actor and an audit entry are #100.

    `authorization` is the Authorization header value sent with every
    delivery (#118): a new value replaces the stored one, blank removes it,
    None keeps it (it is write-only, so a form that only edits the URL never
    has it). Removing the URL removes it too: it belongs to that receiver.

    The host is resolved and must be public (SSRF); the sender checks it
    again before each delivery.

    A save that changes something is published as `agent.webhook_changed`
    to the workspace webhook (K31.5.2), naming `actor`, with indicators
    only (webhook_settings_change): never the URL, the Authorization value
    or the secret. A save that changes nothing publishes nothing.

    Raises InvalidWebhookUrl, InvalidWebhookAuthorization or AgentNotFound.
    """
    normalized = url.strip()
    if normalized:
        # Validates the URL (normalize_webhook_url) and its resolved host.
        resolve_webhook_address.execute(normalized)
    header = None if authorization is None else normalize_webhook_authorization(authorization)
    if not normalized:
        header = ""
    with transaction.atomic():
        agent = agent_gateway.lock_agent(workspace_id, agent_id)
        if agent is None:
            raise AgentNotFound()
        agent_gateway.set_webhook_url(agent_id, normalized)
        if header is not None:
            agent_gateway.set_webhook_authorization(agent_id, header)
        secret = None
        if normalized and not agent.webhook_secret:
            secret = issue_webhook_secret(secrets.token_urlsafe(32))
            agent_gateway.set_webhook_secret(agent_id, secret)
        # `agent` was read before the updates: it holds the settings as
        # they were.
        details = webhook_settings_change(
            agent.webhook_url,
            normalized,
            agent.webhook_authorization,
            agent.webhook_authorization if header is None else header,
            secret_issued=secret is not None,
        )
        if details is not None:
            publish_change.execute(
                actor,
                DispatchEvent.AGENT_WEBHOOK_CHANGED,
                workspace_id,
                Subject(kind=SubjectKind.AGENT, id=agent_id, name=agent.name),
                revision=agent_gateway.bump_revision(agent_id),
                details=details,
                hint=McpHint(tool="list_agents", arguments={}),
            )
    return secret

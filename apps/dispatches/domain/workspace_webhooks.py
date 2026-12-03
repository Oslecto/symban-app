"""The workspace webhook's settings as the agents page shows them (K31.6),
and the rule its URL follows on top of an agent webhook's."""

from dataclasses import dataclass
from datetime import datetime

from apps.agents.domain.exceptions import InvalidWebhookUrl
from apps.dispatches.domain.health import WebhookHealth

HTTPS = "https://"


@dataclass(frozen=True)
class WorkspaceWebhookSettings:
    """What a person sees of the workspace webhook: never the secret (only
    its prefix) nor the Authorization value (only whether one is saved).
    The health fields describe the endpoint, never an agent's status."""

    manager_agent_id: int
    manager_name: str
    url: str
    secret_prefix: str
    has_authorization: bool
    enabled: bool
    health: WebhookHealth
    last_status_code: int | None
    last_error: str
    last_success_at: datetime | None
    last_failure_at: datetime | None


def require_https_url(raw: str) -> str:
    """The workspace webhook URL, stripped. Unlike an agent's webhook it is
    https only (a DB constraint too: it carries a manager's view of the
    whole workspace) and cannot be blank: turning the webhook off, not
    clearing its URL, is how routing stops. The rest of the URL rules
    (normalize_webhook_url) and the SSRF check run after this one.

    Raises InvalidWebhookUrl.
    """
    url = raw.strip()
    if not url:
        raise InvalidWebhookUrl(
            "Enter the workspace webhook URL (https://). To stop using it, turn it off."
        )
    if not url.startswith(HTTPS):
        raise InvalidWebhookUrl("Workspace webhook URL must start with https://.")
    return url

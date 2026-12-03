from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from apps.agents.factories import AgentFactory
from apps.dispatches.domain.outcomes import HttpResponse, NoResponse
from apps.dispatches.models import WebhookDelivery
from apps.tasks.factories import TaskFactory

if TYPE_CHECKING:
    from apps.agents.models import Agent
    from apps.tasks.models import Task

# A made-up signing secret for tests only.
TEST_SECRET = "whsec_" + "s" * 43  # pragma: allowlist secret


def agent_with_webhook(
    task: "Task | None" = None, url: str = "https://agent.example/hook"
) -> "Agent":
    """An agent with a webhook URL and secret, in the workspace of `task`
    (of a new task when None)."""
    task = task or TaskFactory.create()
    return AgentFactory.create(
        workspace=task.column.board.workspace, webhook_url=url, webhook_secret=TEST_SECRET
    )


def sent_activity(agent_id: int) -> list[Any]:
    """The `activity` of each payload stored for the agent, oldest first."""
    rows = WebhookDelivery.objects.filter(agent_id=agent_id).order_by("created_at", "pk")
    return [row.payload["activity"] for row in rows]


@dataclass
class FakeWebhook:
    """Stands in for webhook_gateway.post: records each request, answers
    with the queued responses (CLAUDE.md, mock at the gateway). Installed
    by the `fake_webhook` fixture (conftest.py)."""

    responses: list[HttpResponse | NoResponse]
    calls: list[tuple[str, bytes, dict[str, str]]] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)

    def __call__(
        self, url: str, address: str, body: bytes, headers: dict[str, str]
    ) -> HttpResponse | NoResponse:
        self.calls.append((url, body, headers))
        self.addresses.append(address)
        return self.responses.pop(0)

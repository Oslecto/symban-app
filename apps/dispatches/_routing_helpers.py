"""A workspace set up for routing tests (K31.5): shared by the tests of
the wake-up events (test_workspace_routing.py) and of the business events
published to the workspace webhook (K31.5.2)."""

from apps.agents.domain.actors import Actor
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.gateways import workspace_webhook_gateway
from apps.dispatches.models import WebhookDelivery
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import assign_task
from apps.workspaces.factories import MembershipFactory

AUTHORIZATION = "Bearer mgr-" + "q" * 32  # pragma: allowlist secret


class Workspace:
    """A task, a worker agent with its own webhook, a person, and a
    workspace webhook (off) whose manager is another agent."""

    def __init__(self) -> None:
        self.task = TaskFactory.create(position=0)
        self.id = self.task.column.board.workspace_id
        self.worker = agent_with_webhook(self.task)
        self.subscription = WorkspaceWebhookFactory.create(
            workspace=self.task.column.board.workspace, authorization=AUTHORIZATION
        )
        self.manager = self.subscription.manager_agent
        self.person = Actor.person(MembershipFactory.create(workspace_id=self.id).user_id)

    def turn(self, on: bool) -> None:
        assert workspace_webhook_gateway.set_enabled(self.id, on)

    def assign(self, agent_id: int, actor: Actor | None = None) -> None:
        assign_task.execute(
            self.id, self.task.id, Actor.agent(agent_id), actor=actor or self.person
        )

    def rows(self) -> list[WebhookDelivery]:
        return list(WebhookDelivery.objects.order_by("created_at", "pk"))

    def routed(self) -> list[tuple[str, int | None, int]]:
        """(event, subscription, recipient agent) of each delivery."""
        return [(r.event, r.subscription_id, r.agent_id) for r in self.rows()]

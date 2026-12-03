import factory

from apps.agents.factories import AgentFactory
from apps.dispatches.models import WorkspaceWebhook
from apps.workspaces.factories import WorkspaceFactory


class WorkspaceWebhookFactory(factory.django.DjangoModelFactory[WorkspaceWebhook]):
    """Off by default, like the real thing; pass enabled=True to route."""

    class Meta:
        model = WorkspaceWebhook

    workspace = factory.SubFactory(WorkspaceFactory)
    manager_agent = factory.SubFactory(
        AgentFactory, workspace=factory.SelfAttribute("..workspace"), name="Manager"
    )
    url = "https://manager.example/hook"
    secret = "whsec_" + "m" * 43  # pragma: allowlist secret
    enabled = False

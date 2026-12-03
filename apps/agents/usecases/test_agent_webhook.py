from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.exceptions import (
    AgentNotFound,
    InvalidWebhookAuthorization,
    InvalidWebhookUrl,
    WebhookHostNotAllowed,
    WebhookHostUnresolvable,
)
from apps.agents.factories import AgentFactory
from apps.agents.models import Agent
from apps.agents.usecases import rotate_webhook_secret, set_agent_webhook
from apps.workspaces.factories import WorkspaceFactory

if TYPE_CHECKING:
    from apps.agents.models import Agent as AgentRow

URL = "https://agent.example.com/hooks/kanban"
# A made-up receiver credential for tests only.
AUTHORIZATION = "Bearer grok-" + "t" * 32  # pragma: allowlist secret


@pytest.fixture
def agent(db: None) -> "AgentRow":
    return AgentFactory.create()


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestSetAgentWebhook:
    def test_first_url_stores_it_and_issues_a_secret_once(self, agent: "AgentRow") -> None:
        secret = set_agent_webhook.execute(agent.workspace_id, agent.id, f"  {URL} ")

        stored = Agent.objects.get(pk=agent.pk)
        assert stored.webhook_url == URL
        assert secret is not None and secret.startswith("whsec_") and len(secret) > 40
        assert stored.webhook_secret == secret

    def test_changing_the_url_keeps_the_secret_and_returns_none(self, agent: "AgentRow") -> None:
        first = set_agent_webhook.execute(agent.workspace_id, agent.id, URL)

        again = set_agent_webhook.execute(agent.workspace_id, agent.id, "https://other.example/h")

        stored = Agent.objects.get(pk=agent.pk)
        assert again is None
        assert (stored.webhook_url, stored.webhook_secret) == ("https://other.example/h", first)

    def test_blank_clears_the_url_without_issuing_a_secret(self, agent: "AgentRow") -> None:
        assert set_agent_webhook.execute(agent.workspace_id, agent.id, " ") is None

        stored = Agent.objects.get(pk=agent.pk)
        assert (stored.webhook_url, stored.webhook_secret) == ("", "")

    def test_rejects_an_invalid_url_and_changes_nothing(self, agent: "AgentRow") -> None:
        with pytest.raises(InvalidWebhookUrl):
            set_agent_webhook.execute(agent.workspace_id, agent.id, "ftp://a.example/h")

        assert Agent.objects.get(pk=agent.pk).webhook_url == ""

    @pytest.mark.parametrize(
        "url",
        ["http://127.0.0.1:8765/", "http://localhost:8765/", "http://169.254.169.254/latest"],
    )
    def test_rejects_a_local_url_and_changes_nothing(self, agent: "AgentRow", url: str) -> None:
        with pytest.raises(WebhookHostNotAllowed):
            set_agent_webhook.execute(agent.workspace_id, agent.id, url)

        stored = Agent.objects.get(pk=agent.pk)
        assert (stored.webhook_url, stored.webhook_secret) == ("", "")

    def test_rejects_a_name_that_resolves_to_loopback(
        self, agent: "AgentRow", fake_dns: dict[str, list[str]]
    ) -> None:
        fake_dns["agent.example.com"] = ["127.0.0.1"]

        with pytest.raises(WebhookHostNotAllowed):
            set_agent_webhook.execute(agent.workspace_id, agent.id, URL)

        assert Agent.objects.get(pk=agent.pk).webhook_url == ""

    def test_rejects_an_unresolvable_host(
        self, agent: "AgentRow", fake_dns: dict[str, list[str]]
    ) -> None:
        fake_dns["agent.example.com"] = []

        with pytest.raises(WebhookHostUnresolvable):
            set_agent_webhook.execute(agent.workspace_id, agent.id, URL)

        assert Agent.objects.get(pk=agent.pk).webhook_url == ""

    def test_rejects_an_agent_of_another_workspace(self, agent: "AgentRow") -> None:
        other = WorkspaceFactory.create()

        with pytest.raises(AgentNotFound):
            set_agent_webhook.execute(other.id, agent.id, URL)

        assert Agent.objects.get(pk=agent.pk).webhook_url == ""


def _stored(agent: "AgentRow") -> tuple[str, str]:
    stored = Agent.objects.get(pk=agent.pk)
    return stored.webhook_url, stored.webhook_authorization


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestSetAgentWebhookAuthorization:
    def test_stores_the_value_as_pasted_alongside_the_url(self, agent: "AgentRow") -> None:
        set_agent_webhook.execute(agent.workspace_id, agent.id, URL, f"  {AUTHORIZATION} ")

        assert _stored(agent) == (URL, AUTHORIZATION)

    def test_a_new_value_replaces_the_stored_one(self, agent: "AgentRow") -> None:
        set_agent_webhook.execute(agent.workspace_id, agent.id, URL, AUTHORIZATION)

        set_agent_webhook.execute(agent.workspace_id, agent.id, URL, "Bearer rotated")

        assert _stored(agent) == (URL, "Bearer rotated")

    def test_without_a_value_keeps_the_stored_one(self, agent: "AgentRow") -> None:
        # Write-only: a form never shows it back, so not sending it means
        # "unchanged", as when only the URL is edited.
        set_agent_webhook.execute(agent.workspace_id, agent.id, URL, AUTHORIZATION)

        set_agent_webhook.execute(agent.workspace_id, agent.id, "https://other.example/h")

        assert _stored(agent) == ("https://other.example/h", AUTHORIZATION)

    def test_a_blank_value_removes_it(self, agent: "AgentRow") -> None:
        set_agent_webhook.execute(agent.workspace_id, agent.id, URL, AUTHORIZATION)

        set_agent_webhook.execute(agent.workspace_id, agent.id, URL, "  ")

        assert _stored(agent) == (URL, "")

    def test_clearing_the_url_clears_it_too(self, agent: "AgentRow") -> None:
        set_agent_webhook.execute(agent.workspace_id, agent.id, URL, AUTHORIZATION)

        set_agent_webhook.execute(agent.workspace_id, agent.id, "", AUTHORIZATION)

        assert _stored(agent) == ("", "")

    def test_replay_leaves_the_same_state(self, agent: "AgentRow") -> None:
        first = set_agent_webhook.execute(agent.workspace_id, agent.id, URL, AUTHORIZATION)
        stored_secret = Agent.objects.get(pk=agent.pk).webhook_secret

        again = set_agent_webhook.execute(agent.workspace_id, agent.id, URL, AUTHORIZATION)

        assert (first, again) == (stored_secret, None)
        assert _stored(agent) == (URL, AUTHORIZATION)
        assert Agent.objects.get(pk=agent.pk).webhook_secret == stored_secret

    def test_rejects_an_invalid_value_without_quoting_it_and_changes_nothing(
        self, agent: "AgentRow"
    ) -> None:
        with pytest.raises(InvalidWebhookAuthorization) as caught:
            set_agent_webhook.execute(agent.workspace_id, agent.id, URL, "Bearer a\r\nX-Evil: 1")

        assert "Bearer" not in str(caught.value)
        assert _stored(agent) == ("", "")
        assert Agent.objects.get(pk=agent.pk).webhook_secret == ""


@pytest.mark.integration
@pytest.mark.django_db
@pytest.mark.usefixtures("fake_dns")
class TestRotateWebhookSecret:
    def test_replaces_the_secret_and_returns_the_new_one(self, agent: "AgentRow") -> None:
        old = set_agent_webhook.execute(agent.workspace_id, agent.id, URL)

        new = rotate_webhook_secret.execute(agent.workspace_id, agent.id)

        assert new != old and new.startswith("whsec_")
        assert Agent.objects.get(pk=agent.pk).webhook_secret == new

    def test_rejects_an_agent_of_another_workspace(self, agent: "AgentRow") -> None:
        with pytest.raises(AgentNotFound):
            rotate_webhook_secret.execute(WorkspaceFactory.create().id, agent.id)

        assert Agent.objects.get(pk=agent.pk).webhook_secret == ""

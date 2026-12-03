import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import CredentialsNeedAPerson
from apps.agents.factories import AgentFactory
from apps.integrations.domain.email import address_token_of, is_address_token
from apps.integrations.domain.exceptions import IntegrationNotFound, NotAnEmailIntegration
from apps.integrations.factories import EmailIntegrationFactory, IntegrationFactory
from apps.integrations.models import Integration
from apps.integrations.usecases import issue_email_address
from apps.workspaces.factories import WorkspaceFactory, a_person


def _issue(integration: Integration, actor: Actor | None = None) -> str:
    return issue_email_address.execute(
        integration.board.workspace_id, integration.pk, actor=actor or a_person()
    )


def _token(integration: Integration) -> str:
    return Integration.objects.get(pk=integration.pk).address_token


@pytest.mark.integration
@pytest.mark.django_db
class TestIssueEmailAddress:
    def test_gives_the_integration_an_address_named_after_it(self) -> None:
        integration = EmailIntegrationFactory.create(name="Grafana alerts")

        address = _issue(integration)

        token = _token(integration)
        assert is_address_token(token)
        assert address == f"grafana-alerts-{token}@in.symban.app"
        assert address_token_of(address) == token

    def test_changing_it_kills_the_old_address_at_once(self) -> None:
        integration = EmailIntegrationFactory.create(address_token="aaaaaaaaaa")

        address = _issue(integration)

        assert _token(integration) != "aaaaaaaaaa"
        assert address_token_of(address) == _token(integration)

    def test_an_agent_cannot_issue_it(self) -> None:
        integration = EmailIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(CredentialsNeedAPerson):
            _issue(integration, Actor.agent(agent.pk))

        assert _token(integration) == ""

    def test_another_preset_has_no_address(self) -> None:
        integration = IntegrationFactory.create()

        with pytest.raises(NotAnEmailIntegration):
            _issue(integration)

        assert _token(integration) == ""

    def test_an_integration_of_another_workspace_is_not_found(self) -> None:
        integration = EmailIntegrationFactory.create()

        with pytest.raises(IntegrationNotFound):
            issue_email_address.execute(
                WorkspaceFactory.create().pk, integration.pk, actor=a_person()
            )

        assert _token(integration) == ""

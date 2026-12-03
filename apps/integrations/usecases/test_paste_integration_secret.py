import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import CredentialsNeedAPerson
from apps.agents.factories import AgentFactory
from apps.integrations.domain.exceptions import (
    EmailTakesNoSecret,
    FormTakesNoSecret,
    IntegrationNotFound,
    InvalidIntegrationSecret,
)
from apps.integrations.factories import (
    EmailIntegrationFactory,
    FormIntegrationFactory,
    IntegrationFactory,
)
from apps.integrations.models import Integration
from apps.integrations.usecases import paste_integration_secret
from apps.workspaces.factories import WorkspaceFactory, a_person

PROVIDER_SECRET = "0123456789abcdef0123456789abcdef"  # pragma: allowlist secret


@pytest.fixture
def integration(db: None) -> Integration:
    return IntegrationFactory.create(
        verification="token", token_hash="old-hash", secret_set_at=timezone.now()
    )


def _paste(integration: Integration, secret: str, actor: Actor | None = None) -> None:
    paste_integration_secret.execute(
        integration.board.workspace_id, integration.pk, secret, actor=actor or a_person()
    )


def _row(integration: Integration) -> Integration:
    return Integration.objects.get(pk=integration.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestPasteIntegrationSecret:
    def test_the_providers_secret_becomes_the_hmac_key(self, integration: Integration) -> None:
        _paste(integration, f"  {PROVIDER_SECRET}\n")

        row = _row(integration)
        assert (row.verification, row.secret, row.token_hash) == ("hmac", PROVIDER_SECRET, "")

    def test_refuses_a_blank_secret_and_keeps_the_old_one(self, integration: Integration) -> None:
        with pytest.raises(InvalidIntegrationSecret):
            _paste(integration, "  ")

        assert (_row(integration).verification, _row(integration).token_hash) == (
            "token",
            "old-hash",
        )

    def test_an_agent_may_not(self, integration: Integration) -> None:
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(CredentialsNeedAPerson):
            _paste(integration, PROVIDER_SECRET, Actor.agent(agent.pk))

        assert _row(integration).verification == "token"

    def test_another_workspaces_integration_is_not_found(self, integration: Integration) -> None:
        with pytest.raises(IntegrationNotFound):
            paste_integration_secret.execute(
                WorkspaceFactory.create().pk, integration.pk, PROVIDER_SECRET, actor=a_person()
            )


@pytest.mark.integration
@pytest.mark.django_db
def test_a_public_form_takes_no_secret() -> None:
    form = FormIntegrationFactory.create()

    with pytest.raises(FormTakesNoSecret):
        _paste(form, "provider-secret")

    row = _row(form)
    assert (row.verification, row.secret, row.token_hash, row.secret_set_at) == ("", "", "", None)


@pytest.mark.integration
@pytest.mark.django_db
def test_an_email_integration_takes_no_secret() -> None:
    email = EmailIntegrationFactory.create()

    with pytest.raises(EmailTakesNoSecret):
        _paste(email, "provider-secret")

    row = _row(email)
    assert (row.verification, row.secret, row.token_hash, row.secret_set_at) == ("", "", "", None)

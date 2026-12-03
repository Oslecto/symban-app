import hashlib

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import CredentialsNeedAPerson
from apps.agents.factories import AgentFactory
from apps.integrations._delivery_helpers import body_of, signature
from apps.integrations.domain.exceptions import (
    EmailTakesNoSecret,
    FormTakesNoSecret,
    IntegrationNotFound,
    InvalidVerification,
)
from apps.integrations.factories import (
    EmailIntegrationFactory,
    FormIntegrationFactory,
    IntegrationFactory,
)
from apps.integrations.models import Integration
from apps.integrations.usecases import generate_integration_secret
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.fixture
def integration(db: None) -> Integration:
    return IntegrationFactory.create()


def _generate(integration: Integration, verification: str, actor: Actor | None = None) -> str:
    return generate_integration_secret.execute(
        integration.board.workspace_id, integration.pk, verification, actor=actor or a_person()
    )


def _row(integration: Integration) -> Integration:
    return Integration.objects.get(pk=integration.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestGenerateIntegrationSecret:
    def test_an_hmac_secret_is_shown_once_and_kept_to_check_signatures(
        self, integration: Integration
    ) -> None:
        secret = _generate(integration, "hmac")

        row = _row(integration)
        assert secret.startswith("symh_") and len(secret) > 40
        assert (row.verification, row.secret, row.token_hash) == ("hmac", secret, "")
        assert row.secret_set_at is not None

    def test_a_token_is_kept_only_as_its_hash(self, integration: Integration) -> None:
        token = _generate(integration, "token")

        row = _row(integration)
        assert (row.verification, row.secret) == ("token", "")
        assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()

    def test_generating_again_rotates_the_secret(self, integration: Integration) -> None:
        first = _generate(integration, "hmac")

        second = _generate(integration, "hmac")

        assert first != second
        assert _row(integration).secret == second
        assert signature(body_of({}), first) != signature(body_of({}), second)

    @pytest.mark.parametrize(
        "make_actor",
        [lambda board: Actor.agent(AgentFactory.create(board=board).pk), None],
        ids=["agent", "integration"],
    )
    def test_only_a_person_may(self, integration: Integration, make_actor: object) -> None:
        # ADR-001, "Integration secrets": MCP never issues a credential.
        actor = (
            Actor.integration(integration.pk)
            if make_actor is None
            else make_actor(integration.board)  # type: ignore[operator] # a lambda from the parametrize list
        )

        with pytest.raises(CredentialsNeedAPerson):
            _generate(integration, "hmac", actor)

        assert _row(integration).verification == ""

    def test_refuses_an_unknown_verification(self, integration: Integration) -> None:
        with pytest.raises(InvalidVerification):
            _generate(integration, "basic")

    def test_another_workspaces_integration_is_not_found(self, integration: Integration) -> None:
        with pytest.raises(IntegrationNotFound):
            generate_integration_secret.execute(
                WorkspaceFactory.create().pk, integration.pk, "hmac", actor=a_person()
            )

        assert _row(integration).verification == ""


@pytest.mark.integration
@pytest.mark.django_db
def test_a_public_form_takes_no_secret() -> None:
    form = FormIntegrationFactory.create()

    with pytest.raises(FormTakesNoSecret):
        _generate(form, "hmac")

    row = _row(form)
    assert (row.verification, row.secret, row.token_hash, row.secret_set_at) == ("", "", "", None)


@pytest.mark.integration
@pytest.mark.django_db
def test_an_email_integration_takes_no_secret() -> None:
    email = EmailIntegrationFactory.create()

    with pytest.raises(EmailTakesNoSecret):
        _generate(email, "hmac")

    row = _row(email)
    assert (row.verification, row.secret, row.token_hash, row.secret_set_at) == ("", "", "", None)

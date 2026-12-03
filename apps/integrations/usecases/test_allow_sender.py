import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.integrations._delivery_helpers import rejected_email
from apps.integrations.domain.email import EmailSettings, email_json
from apps.integrations.domain.email_content import NOT_AUTHENTICATED, SENDER_NOT_ALLOWED
from apps.integrations.domain.exceptions import (
    IntegrationNotFound,
    InvalidEmailSettings,
    NoSenderToAllow,
    NotAnEmailIntegration,
)
from apps.integrations.factories import (
    EmailIntegrationFactory,
    IntegrationDeliveryFactory,
    IntegrationFactory,
)
from apps.integrations.models import Integration
from apps.integrations.usecases import allow_sender
from apps.workspaces.factories import a_person


def _inbox(*allowed: str) -> Integration:
    return EmailIntegrationFactory.create(email=email_json(EmailSettings(allowed_senders=allowed)))


def _allowed(integration: Integration) -> list[str]:
    integration.refresh_from_db()
    return list(integration.email["allowed_senders"])


def _allow(integration: Integration, delivery_id: int, actor: Actor | None = None) -> str:
    return allow_sender.execute(
        integration.board.workspace_id, integration.pk, delivery_id, actor=actor or a_person()
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestAllowSender:
    def test_adds_the_refused_sender_to_the_list(self) -> None:
        inbox = _inbox("ana@example.com")
        refused = rejected_email(inbox, "Bob@Acme.com")

        allowed = _allow(inbox, refused.pk)

        assert allowed == "bob@acme.com"
        assert _allowed(inbox) == ["ana@example.com", "bob@acme.com"]

    def test_replay_adds_it_once(self) -> None:
        inbox = _inbox("ana@example.com")
        refused = rejected_email(inbox, "bob@acme.com")

        first, again = _allow(inbox, refused.pk), _allow(inbox, refused.pk)

        assert first == again == "bob@acme.com"
        assert _allowed(inbox) == ["ana@example.com", "bob@acme.com"]

    def test_only_a_delivery_turned_away_for_its_sender(self) -> None:
        inbox = _inbox()
        unverified = rejected_email(inbox, "bob@acme.com", reason=NOT_AUTHENTICATED)

        with pytest.raises(NoSenderToAllow):
            _allow(inbox, unverified.pk)

        assert _allowed(inbox) == []

    def test_not_a_delivery_that_was_taken(self) -> None:
        inbox = _inbox()
        taken = IntegrationDeliveryFactory.create(
            integration=inbox, reason=SENDER_NOT_ALLOWED, status="applied"
        )

        with pytest.raises(NoSenderToAllow):
            _allow(inbox, taken.pk)

    def test_not_another_integrations_delivery(self) -> None:
        inbox = _inbox()
        other = rejected_email(
            EmailIntegrationFactory.create(column__board=inbox.board), "bob@acme.com"
        )

        with pytest.raises(NoSenderToAllow):
            _allow(inbox, other.pk)

        assert _allowed(inbox) == []

    def test_another_workspaces_integration_is_not_found(self) -> None:
        inbox = _inbox()
        refused = rejected_email(inbox, "bob@acme.com")

        with pytest.raises(IntegrationNotFound):
            allow_sender.execute(
                inbox.board.workspace_id + 1000, inbox.pk, refused.pk, actor=a_person()
            )

    def test_only_an_email_integration(self) -> None:
        webhook = IntegrationFactory.create()

        with pytest.raises(NotAnEmailIntegration):
            _allow(webhook, IntegrationDeliveryFactory.create(integration=webhook).pk)

    def test_the_list_keeps_its_limit(self) -> None:
        inbox = _inbox(*(f"s{n}@example.com" for n in range(50)))
        refused = rejected_email(inbox, "bob@acme.com")

        with pytest.raises(InvalidEmailSettings):
            _allow(inbox, refused.pk)

        assert len(_allowed(inbox)) == 50

    def test_an_agent_only_on_its_own_board(self) -> None:
        inbox = _inbox()
        refused = rejected_email(inbox, "bob@acme.com")
        stranger = AgentFactory.create(board__workspace=inbox.board.workspace)

        with pytest.raises(ActingAgentOnAnotherBoard):
            _allow(inbox, refused.pk, Actor.agent(stranger.pk))

        assert _allowed(inbox) == []

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent, agent_event
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.integrations.domain.exceptions import IntegrationNotFound
from apps.integrations.factories import IntegrationFactory
from apps.integrations.models import Integration
from apps.integrations.usecases import set_integration_enabled
from apps.workspaces.factories import a_person


@pytest.fixture
def integration(db: None) -> Integration:
    return IntegrationFactory.create()


def _set(
    integration: Integration,
    enabled: bool,
    actor: Actor | None = None,
    event: AgentEvent | None = None,
) -> set_integration_enabled.SwitchedIntegration:
    return set_integration_enabled.execute(
        integration.board.workspace_id,
        integration.pk,
        enabled,
        actor=actor or a_person(),
        event=event,
    )


def _enabled(integration: Integration) -> bool:
    return Integration.objects.get(pk=integration.pk).enabled


@pytest.mark.integration
@pytest.mark.django_db
class TestSetIntegrationEnabled:
    def test_a_person_turns_it_off_and_on(self, integration: Integration) -> None:
        off = _set(integration, False)
        assert (_enabled(integration), off.changed, off.integration.enabled) == (False, True, False)

        on = _set(integration, True)
        assert (_enabled(integration), on.changed) == (True, True)

    def test_idempotent_the_state_it_already_has_is_no_change(
        self, integration: Integration
    ) -> None:
        result = _set(integration, True)

        assert (_enabled(integration), result.changed) == (True, False)

    def test_an_agent_of_another_board_is_refused(self, integration: Integration) -> None:
        agent = AgentFactory.create(
            board=BoardFactory.create(workspace=integration.board.workspace)
        )

        with pytest.raises(ActingAgentOnAnotherBoard):
            _set(integration, False, Actor.agent(agent.pk))
        assert _enabled(integration) is True

    def test_an_integration_of_another_workspace_reads_as_missing(
        self, integration: Integration
    ) -> None:
        with pytest.raises(IntegrationNotFound):
            set_integration_enabled.execute(
                BoardFactory.create().workspace_id, integration.pk, False, actor=a_person()
            )

    def test_replay_answers_the_first_result_and_changes_nothing(
        self, integration: Integration
    ) -> None:
        agent = AgentFactory.create(board=integration.board)
        actor, event = Actor.agent(agent.pk), agent_event(agent.pk, "switch-1")

        first = _set(integration, False, actor, event=event)
        again = _set(integration, True, actor, event=event)

        assert (again.changed, again.integration.enabled) == (first.changed, False)
        assert _enabled(integration) is False

import pytest

from apps.agents.domain.actors import Actor, ActorKind


@pytest.mark.unit
class TestActor:
    def test_builds_a_person(self) -> None:
        assert Actor.person(7) == Actor(ActorKind.PERSON, 7)

    def test_builds_an_agent(self) -> None:
        assert Actor.agent(7) == Actor(ActorKind.AGENT, 7)

    def test_a_person_and_an_agent_with_the_same_id_differ(self) -> None:
        assert Actor.person(7) != Actor.agent(7)

    def test_tells_an_agent_from_a_person(self) -> None:
        assert (Actor.agent(1).is_agent, Actor.person(1).is_agent) == (True, False)

    def test_builds_an_integration(self) -> None:
        # K134.2: an integration authors what its deliveries do (ADR-002).
        assert Actor.integration(7) == Actor(ActorKind.INTEGRATION, 7)

    def test_an_integration_is_neither_an_agent_nor_a_person(self) -> None:
        integration = Actor.integration(7)

        assert integration not in {Actor.agent(7), Actor.person(7)}
        assert (integration.is_agent, integration.is_integration) == (False, True)

    def test_only_an_integration_is_one(self) -> None:
        assert (Actor.agent(1).is_integration, Actor.person(1).is_integration) == (False, False)

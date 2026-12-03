import pytest

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.triggers import agents_to_trigger, manager_is_actor


@pytest.mark.unit
class TestAgentsToTrigger:
    def test_a_person_triggers_every_agent_once_in_order(self) -> None:
        assert agents_to_trigger(Actor.person(1), [5, 3, 5]) == [5, 3]

    def test_an_agent_never_triggers_itself(self) -> None:
        assert agents_to_trigger(Actor.agent(3), [5, 3]) == [5]

    def test_an_agent_with_the_same_id_as_a_person_is_still_triggered(self) -> None:
        assert agents_to_trigger(Actor.person(3), [3]) == [3]


@pytest.mark.unit
class TestManagerIsActor:
    def test_the_manager_acting_is_its_own_echo(self) -> None:
        assert manager_is_actor(Actor.agent(7), manager_agent_id=7) is True

    def test_another_agent_is_not(self) -> None:
        assert manager_is_actor(Actor.agent(8), manager_agent_id=7) is False

    def test_a_person_with_the_managers_id_is_not(self) -> None:
        assert manager_is_actor(Actor.person(7), manager_agent_id=7) is False

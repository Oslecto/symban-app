import pytest
from django.db import IntegrityError, transaction

from apps.agents.domain.events import agent_event, workspace_token_event
from apps.agents.domain.exceptions import EventIdUsedByAnotherAction
from apps.agents.factories import AgentFactory
from apps.agents.gateways import event_gateway
from apps.agents.models import Agent, ProcessedEvent, WorkspaceToken
from apps.workspaces.factories import WorkspaceFactory


def _token(label: str = "") -> WorkspaceToken:
    workspace = WorkspaceFactory.create()
    return WorkspaceToken.objects.create(
        workspace=workspace, label=label, prefix="kbw_x", token_hash=f"hash-{label}"
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestWorkspaceTokenOwner:
    """K65: an event keyed by a workspace token instead of an agent."""

    def test_claims_once_and_answers_the_first_result(self) -> None:
        token = _token()
        event = workspace_token_event(token.pk, "evt-1")

        assert event_gateway.claim(event, "create_board") is True
        event_gateway.save_result(event, {"board_id": 7})

        assert event_gateway.claim(event, "create_board") is False
        assert event_gateway.get_result(event) == {"board_id": 7}
        row = ProcessedEvent.objects.get()
        assert (row.agent_id, row.workspace_token_id, row.event_id) == (None, token.pk, "evt-1")

    def test_two_tokens_with_the_same_event_id_are_two_events(self) -> None:
        first, second = _token("a"), _token("b")

        assert event_gateway.claim(workspace_token_event(first.pk, "same"), "create_board") is True
        assert event_gateway.claim(workspace_token_event(second.pk, "same"), "create_board") is True
        event_gateway.save_result(workspace_token_event(first.pk, "same"), {"n": 1})
        event_gateway.save_result(workspace_token_event(second.pk, "same"), {"n": 2})

        assert event_gateway.get_result(workspace_token_event(first.pk, "same")) == {"n": 1}
        assert event_gateway.get_result(workspace_token_event(second.pk, "same")) == {"n": 2}

    def test_an_agent_and_a_token_with_the_same_ids_are_two_events(self) -> None:
        token = _token()
        agent = AgentFactory.create(workspace_id=token.workspace_id)

        assert event_gateway.claim(agent_event(agent.pk, "same"), "create_board") is True
        assert event_gateway.claim(workspace_token_event(token.pk, "same"), "create_board") is True
        event_gateway.save_result(agent_event(agent.pk, "same"), {"by": "agent"})
        event_gateway.save_result(workspace_token_event(token.pk, "same"), {"by": "token"})

        assert event_gateway.get_result(agent_event(agent.pk, "same")) == {"by": "agent"}
        assert event_gateway.get_result(workspace_token_event(token.pk, "same")) == {"by": "token"}
        assert ProcessedEvent.objects.count() == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentOwner:
    def test_claims_once_and_answers_the_first_result(self) -> None:
        agent = AgentFactory.create()
        event = agent_event(agent.pk, "evt-1")

        assert event_gateway.claim(event, "create_board") is True
        event_gateway.save_result(event, {"task_id": 3})

        assert event_gateway.claim(event, "create_board") is False
        assert event_gateway.get_result(event) == {"task_id": 3}
        row = ProcessedEvent.objects.get()
        assert (row.agent_id, row.workspace_token_id) == (agent.pk, None)


@pytest.mark.integration
@pytest.mark.django_db
class TestAction:
    """K431: an event_id answers only the action that spent it."""

    def test_records_the_action_that_spent_the_event_id(self) -> None:
        agent = AgentFactory.create()

        event_gateway.claim(agent_event(agent.pk, "evt-1"), "add_comment")

        assert ProcessedEvent.objects.get().action == "add_comment"

    def test_replay_by_another_action_is_refused_and_records_nothing(self) -> None:
        agent = AgentFactory.create()
        event = agent_event(agent.pk, "evt-1")
        event_gateway.claim(event, "add_comment")
        event_gateway.save_result(event, {"activity_id": 4})

        with pytest.raises(
            EventIdUsedByAnotherAction,
            match=r'^event_id "evt-1" was already used for a different action \(add_comment\); '
            r"send this action with a new event_id\.$",
        ):
            event_gateway.claim(event, "transition_task")

        row = ProcessedEvent.objects.get()
        assert (row.action, row.result) == ("add_comment", {"activity_id": 4})

    def test_replay_by_another_action_of_a_token_event_is_refused(self) -> None:
        event = workspace_token_event(_token().pk, "evt-1")
        event_gateway.claim(event, "create_board")

        with pytest.raises(EventIdUsedByAnotherAction, match=r"\(create_board\)"):
            event_gateway.claim(event, "create_agent")

    def test_a_row_from_before_the_action_was_recorded_replays_as_before(self) -> None:
        agent = AgentFactory.create()
        ProcessedEvent.objects.create(agent=agent, event_id="old-1", result={"task_id": 9})

        assert event_gateway.claim(agent_event(agent.pk, "old-1"), "create_task") is False


@pytest.mark.integration
@pytest.mark.django_db
class TestOwnerConstraints:
    """The database, not the gateway, keeps exactly one owner per row."""

    def _agent_and_token(self) -> tuple[Agent, WorkspaceToken]:
        token = _token()
        return AgentFactory.create(workspace_id=token.workspace_id), token

    def test_refuses_a_row_without_an_owner(self) -> None:
        with (
            pytest.raises(IntegrityError, match="processed_event_has_one_owner"),
            transaction.atomic(),
        ):
            ProcessedEvent.objects.create(event_id="orphan")

    def test_refuses_a_row_with_both_owners(self) -> None:
        agent, token = self._agent_and_token()
        with (
            pytest.raises(IntegrityError, match="processed_event_has_one_owner"),
            transaction.atomic(),
        ):
            ProcessedEvent.objects.create(agent=agent, workspace_token=token, event_id="both")

    def test_refuses_the_same_event_id_twice_for_one_token(self) -> None:
        token = _token()
        ProcessedEvent.objects.create(workspace_token=token, event_id="dup")
        with (
            pytest.raises(IntegrityError, match="unique_event_per_workspace_token"),
            transaction.atomic(),
        ):
            ProcessedEvent.objects.create(workspace_token=token, event_id="dup")

    def test_still_refuses_the_same_event_id_twice_for_one_agent(self) -> None:
        agent = AgentFactory.create()
        ProcessedEvent.objects.create(agent=agent, event_id="dup")
        with pytest.raises(IntegrityError, match="unique_event_per_agent"), transaction.atomic():
            ProcessedEvent.objects.create(agent=agent, event_id="dup")

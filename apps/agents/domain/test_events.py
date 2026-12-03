import pytest

from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import (
    MAX_EVENT_ID_LENGTH,
    AgentEvent,
    WorkspaceTokenEvent,
    agent_event,
    keyed_event,
    workspace_token_event,
)
from apps.agents.domain.exceptions import InvalidEventId


@pytest.mark.unit
class TestAgentEvent:
    def test_keeps_the_id_exactly_but_stripped(self) -> None:
        assert agent_event(3, " Evt-01 ") == AgentEvent(agent_id=3, event_id="Evt-01")

    @pytest.mark.parametrize("raw", ["", "   "])
    def test_rejects_a_blank_id(self, raw: str) -> None:
        with pytest.raises(InvalidEventId, match=r"^event_id is required\.$"):
            agent_event(3, raw)

    def test_accepts_an_id_at_the_limit(self) -> None:
        assert agent_event(3, "x" * MAX_EVENT_ID_LENGTH).event_id == "x" * MAX_EVENT_ID_LENGTH

    def test_rejects_an_id_over_the_limit(self) -> None:
        with pytest.raises(InvalidEventId, match="at most 100 characters"):
            agent_event(3, "x" * (MAX_EVENT_ID_LENGTH + 1))


@pytest.mark.unit
class TestWorkspaceTokenEvent:
    def test_keeps_the_id_exactly_but_stripped(self) -> None:
        assert workspace_token_event(4, " Evt-01 ") == WorkspaceTokenEvent(
            workspace_token_id=4, event_id="Evt-01"
        )

    def test_is_not_the_agent_event_of_the_same_numbers(self) -> None:
        # Agent 4 and workspace token 4 are different owners (K65).
        assert workspace_token_event(4, "e") != agent_event(4, "e")

    @pytest.mark.parametrize("raw", ["", "   "])
    def test_rejects_a_blank_id(self, raw: str) -> None:
        with pytest.raises(InvalidEventId, match=r"^event_id is required\.$"):
            workspace_token_event(4, raw)

    def test_accepts_an_id_at_the_limit(self) -> None:
        event = workspace_token_event(4, "x" * MAX_EVENT_ID_LENGTH)
        assert event.event_id == "x" * MAX_EVENT_ID_LENGTH

    def test_rejects_an_id_over_the_limit(self) -> None:
        with pytest.raises(InvalidEventId, match="at most 100 characters"):
            workspace_token_event(4, "x" * (MAX_EVENT_ID_LENGTH + 1))


@pytest.mark.unit
class TestKeyedEvent:
    """K65.2: who a create_board/create_agent replay is keyed by."""

    def test_an_acting_agent_keys_it_whatever_the_credential(self) -> None:
        auth = AuthContext.for_workspace_token(workspace_id=3, token_id=5)

        assert keyed_event(7, auth, " e-1 ") == AgentEvent(agent_id=7, event_id="e-1")

    def test_a_workspace_token_with_no_agent_keys_it_by_the_token(self) -> None:
        auth = AuthContext.for_workspace_token(workspace_id=3, token_id=5)

        assert keyed_event(None, auth, " e-1 ") == WorkspaceTokenEvent(
            workspace_token_id=5, event_id="e-1"
        )

    def test_an_agent_token_always_has_an_agent(self) -> None:
        # The protocol resolves an agent token without as_agent to its own
        # agent before the tool runs; reaching here without one is a bug.
        auth = AuthContext.for_agent_token(workspace_id=3, token_id=12, agent_id=7)

        with pytest.raises(ValueError, match="agent token always acts as an agent"):
            keyed_event(None, auth, "e-1")

    def test_validates_the_event_id(self) -> None:
        auth = AuthContext.for_workspace_token(workspace_id=3, token_id=5)

        with pytest.raises(InvalidEventId, match=r"^event_id is required\.$"):
            keyed_event(None, auth, "  ")

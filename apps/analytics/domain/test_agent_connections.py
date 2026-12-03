from dataclasses import replace
from datetime import UTC, datetime

import pytest

from apps.analytics.domain.agent_connections import AgentConnection, agent_connected_event
from apps.analytics.domain.events import AGENT_CONNECTED, AnalyticsEvent

AT = datetime(2026, 11, 19, 21, tzinfo=UTC)


OAUTH = AgentConnection(
    workspace_id=3,
    agent_id=7,
    board_id=11,
    oauth=True,
    person_id=2,
    client_name="Claude",
    first_in_workspace=True,
    workspace_name="Acme",
    board_name="Roadmap",
    agent_name="Dev",
)


@pytest.mark.unit
class TestAgentConnectedEvent:
    def test_an_oauth_connection_names_its_client_and_counts_under_its_person(self) -> None:
        assert agent_connected_event(OAUTH, AT) == AnalyticsEvent(
            AGENT_CONNECTED,
            time=AT,
            user_id=2,
            workspace_id=3,
            properties={
                "agent_id": 7,
                "board_id": 11,
                "auth_kind": "oauth",
                "mcp_client": "Claude",
                "is_first_agent_in_workspace": True,
                "actor_kind": "agent",
                "workspace_name": "Acme",
                "board_name": "Roadmap",
                "agent_name": "Dev",
            },
        )

    def test_a_static_token_is_token_and_never_sends_its_label(self) -> None:
        # A static token's label is text a person typed, not a client name.
        event = agent_connected_event(
            replace(OAUTH, oauth=False, client_name="Ana's laptop", first_in_workspace=False), AT
        )

        assert event.properties == {
            "agent_id": 7,
            "board_id": 11,
            "auth_kind": "token",
            "is_first_agent_in_workspace": False,
            "actor_kind": "agent",
            "workspace_name": "Acme",
            "board_name": "Roadmap",
            "agent_name": "Dev",
        }

    def test_an_oauth_connection_without_a_client_name_sends_none(self) -> None:
        assert (
            "mcp_client" not in agent_connected_event(replace(OAUTH, client_name=""), AT).properties
        )

    def test_without_a_person_it_counts_under_the_agent_as_a_device(self) -> None:
        # An agent token, or a credential whose person was deleted.
        event = agent_connected_event(replace(OAUTH, person_id=None), AT)

        assert (event.user_id, event.device_id) == (None, "agent-7")

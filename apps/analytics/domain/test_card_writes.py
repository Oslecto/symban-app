from dataclasses import replace
from datetime import UTC, datetime

import pytest

from apps.agents.domain.actors import Actor
from apps.analytics.domain.card_writes import CardAction, CardWrite, card_written_event
from apps.analytics.domain.events import CARD_WRITTEN, AnalyticsEvent

AT = datetime(2026, 11, 19, 22, tzinfo=UTC)

BY_PERSON = CardWrite(
    workspace_id=3,
    board_id=11,
    task_id=29,
    action=CardAction.MOVE,
    actor=Actor.person(5),
    workspace_name="Acme",
    board_name="Roadmap",
)


@pytest.mark.unit
class TestCardWrittenEvent:
    def test_a_person_writes_from_the_web_under_their_own_id(self) -> None:
        assert card_written_event(BY_PERSON, AT) == AnalyticsEvent(
            CARD_WRITTEN,
            time=AT,
            user_id=5,
            workspace_id=3,
            properties={
                "board_id": 11,
                "task_id": 29,
                "action": "move",
                "actor_kind": "person",
                "source": "web",
                "is_first_agent_write_in_workspace": False,
                "workspace_name": "Acme",
                "board_name": "Roadmap",
            },
        )

    def test_an_agent_writes_over_mcp_under_the_person_behind_its_credential(self) -> None:
        write = replace(
            BY_PERSON,
            action=CardAction.COMMENT,
            actor=Actor.agent(7),
            agent_name="Dev",
            person_id=2,
            first_agent_write=True,
        )

        assert card_written_event(write, AT) == AnalyticsEvent(
            CARD_WRITTEN,
            time=AT,
            user_id=2,
            workspace_id=3,
            properties={
                "board_id": 11,
                "task_id": 29,
                "action": "comment",
                "actor_kind": "agent",
                "agent_id": 7,
                "source": "mcp",
                "is_first_agent_write_in_workspace": True,
                "workspace_name": "Acme",
                "board_name": "Roadmap",
                "agent_name": "Dev",
            },
        )

    def test_an_agent_without_a_person_counts_as_its_own_device(self) -> None:
        event = card_written_event(replace(BY_PERSON, actor=Actor.agent(7)), AT)

        assert (event.user_id, event.device_id) == (None, "agent-7")

    def test_an_email_integration_writes_from_email_as_its_own_device(self) -> None:
        write = replace(BY_PERSON, action=CardAction.CREATE, actor=Actor.integration(4), email=True)

        event = card_written_event(write, AT)

        assert (event.user_id, event.device_id) == (None, "integration-4")
        assert (event.properties["actor_kind"], event.properties["source"]) == (
            "integration",
            "email",
        )
        assert "agent_id" not in event.properties
        assert "agent_name" not in event.properties

    def test_an_integration_counts_under_the_workspaces_owner(self) -> None:
        write = replace(BY_PERSON, actor=Actor.integration(4), person_id=2)

        event = card_written_event(write, AT)

        assert (event.user_id, event.device_id) == (2, None)
        assert (event.properties["actor_kind"], event.properties["source"]) == (
            "integration",
            "integration",
        )

    def test_a_webhook_or_form_integration_writes_from_integration(self) -> None:
        event = card_written_event(replace(BY_PERSON, actor=Actor.integration(4)), AT)

        assert event.properties["source"] == "integration"

    def test_every_action_has_its_own_value(self) -> None:
        assert [action.value for action in CardAction] == [
            "create",
            "move",
            "update",
            "comment",
            "agent_status",
            "assign",
        ]

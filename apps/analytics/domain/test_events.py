from datetime import UTC, datetime

import pytest

from apps.analytics.domain import events
from apps.analytics.domain.events import (
    CHECK_EVENT,
    GROUP_IDENTIFY,
    AnalyticsEvent,
    amplitude_event,
)
from apps.analytics.domain.exceptions import InvalidAnalyticsEvent, UnknownAnalyticsEvent

AT = datetime(2026, 11, 19, 20, 0, 0, 123000, tzinfo=UTC)
INSERT_ID = "0b6c1c0e-6d0c-4a8f-9a59-0f2f7d1c2b3a"


@pytest.fixture
def plan_event(monkeypatch: pytest.MonkeyPatch) -> str:
    """A registered event with one allowed property, as K207 to K210 add theirs."""
    monkeypatch.setitem(events.EVENTS, "board_created", frozenset({"template", "columns"}))
    return "board_created"


@pytest.mark.unit
class TestAnalyticsEvent:
    def test_refuses_an_event_missing_from_the_registry(self) -> None:
        with pytest.raises(UnknownAnalyticsEvent, match="not_registered"):
            AnalyticsEvent("not_registered", time=AT, user_id=1)

    def test_refuses_a_property_the_event_does_not_allow(self, plan_event: str) -> None:
        # The allowlist is the barrier against an email or a card's text
        # slipping into the properties.
        with pytest.raises(UnknownAnalyticsEvent, match="email"):
            AnalyticsEvent(plan_event, time=AT, user_id=1, properties={"email": "a@b.c"})

    def test_refuses_an_event_with_neither_user_nor_device(self) -> None:
        with pytest.raises(InvalidAnalyticsEvent):
            AnalyticsEvent(CHECK_EVENT, time=AT)

    def test_refuses_a_group_property_other_than_the_name(self) -> None:
        # The same barrier as the event properties': a group is the
        # workspace, and its name is all it may carry.
        with pytest.raises(UnknownAnalyticsEvent, match="owner_email"):
            AnalyticsEvent(
                GROUP_IDENTIFY,
                time=AT,
                user_id=1,
                workspace_id=3,
                group_properties={"name": "Acme", "owner_email": "a@b.c"},
            )

    def test_refuses_group_properties_on_any_other_event(self) -> None:
        with pytest.raises(UnknownAnalyticsEvent, match="name"):
            AnalyticsEvent(CHECK_EVENT, time=AT, user_id=1, group_properties={"name": "Acme"})

    def test_refuses_a_group_identify_without_a_workspace(self) -> None:
        with pytest.raises(InvalidAnalyticsEvent):
            AnalyticsEvent(GROUP_IDENTIFY, time=AT, user_id=1, group_properties={"name": "Acme"})

    def test_refuses_a_naive_time(self) -> None:
        with pytest.raises(InvalidAnalyticsEvent):
            AnalyticsEvent(CHECK_EVENT, time=datetime(2026, 11, 19), device_id="d")


@pytest.mark.unit
class TestAmplitudeEvent:
    def test_carries_the_person_and_the_workspace_as_property_and_group(
        self, plan_event: str
    ) -> None:
        event = AnalyticsEvent(
            plan_event,
            time=AT,
            user_id=12,
            workspace_id=3,
            properties={"template": "dev", "columns": 5},
        )

        assert amplitude_event(event, INSERT_ID) == {
            "event_type": "board_created",
            "user_id": "12",
            "time": 1795118400123,
            "insert_id": INSERT_ID,
            "event_properties": {"template": "dev", "columns": 5, "workspace_id": 3},
            "groups": {"workspace": "3"},
        }

    def test_a_visitor_goes_by_device_and_without_a_workspace(self) -> None:
        event = AnalyticsEvent(CHECK_EVENT, time=AT, device_id="symban-check")

        assert amplitude_event(event, INSERT_ID) == {
            "event_type": CHECK_EVENT,
            "device_id": "symban-check",
            "time": 1795118400123,
            "insert_id": INSERT_ID,
            "event_properties": {},
        }

    def test_a_group_identify_sets_the_workspace_groups_properties(self) -> None:
        event = AnalyticsEvent(
            GROUP_IDENTIFY,
            time=AT,
            user_id=12,
            workspace_id=3,
            group_properties={"name": "Acme"},
        )

        assert amplitude_event(event, INSERT_ID) == {
            "event_type": "$groupidentify",
            "user_id": "12",
            "time": 1795118400123,
            "insert_id": INSERT_ID,
            "event_properties": {"workspace_id": 3},
            "groups": {"workspace": "3"},
            "group_properties": {"name": "Acme"},
        }

from datetime import UTC, datetime

import pytest

from apps.analytics.domain.events import CARD_WRITTEN, GROUP_IDENTIFY, AnalyticsEvent
from apps.analytics.domain.workspace_groups import workspace_group_event

AT = datetime(2026, 11, 20, 23, tzinfo=UTC)


@pytest.mark.unit
class TestWorkspaceGroupEvent:
    def test_names_the_events_workspace_under_its_user_and_device(self) -> None:
        event = AnalyticsEvent(CARD_WRITTEN, time=AT, user_id=5, device_id="d-1", workspace_id=3)

        assert workspace_group_event(event, "Acme") == AnalyticsEvent(
            GROUP_IDENTIFY,
            time=AT,
            user_id=5,
            device_id="d-1",
            workspace_id=3,
            group_properties={"name": "Acme"},
        )

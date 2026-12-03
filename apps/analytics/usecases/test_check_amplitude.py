import pytest

from apps.analytics._amplitude_helpers import FakeAmplitude
from apps.analytics.domain.events import CHECK_EVENT
from apps.analytics.domain.exceptions import AnalyticsOff
from apps.analytics.usecases import check_amplitude


@pytest.mark.integration
class TestCheckAmplitude:
    def test_refuses_to_run_without_the_api_key(self) -> None:
        with pytest.raises(AnalyticsOff):
            check_amplitude.execute()

    def test_sends_one_check_event_as_the_check_device(self, fake_amplitude: FakeAmplitude) -> None:
        check_amplitude.execute()

        [event] = fake_amplitude.events
        assert event["event_type"] == CHECK_EVENT
        assert event["device_id"] == check_amplitude.DEVICE_ID == "symban-check"
        assert "user_id" not in event
        assert event["event_properties"] == {}

    def test_each_check_is_a_new_event_to_amplitude(self, fake_amplitude: FakeAmplitude) -> None:
        check_amplitude.execute()
        check_amplitude.execute()

        first, second = fake_amplitude.events
        assert first["insert_id"] != second["insert_id"]

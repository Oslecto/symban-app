from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from apps.analytics._amplitude_helpers import FakeAmplitude, Reply
from apps.analytics.conftest import API_KEY


def run() -> str:
    out = StringIO()
    call_command("amplitude_check", stdout=out)
    return out.getvalue()


@pytest.mark.integration
class TestAmplitudeCheck:
    def test_says_analytics_is_off_without_the_key(self) -> None:
        with pytest.raises(CommandError) as raised:
            run()

        assert str(raised.value) == (
            "Analytics is off: AMPLITUDE_API_KEY is not set. Nothing was sent."
        )

    def test_reports_the_event_amplitude_took(self, fake_amplitude: FakeAmplitude) -> None:
        output = run()

        assert len(fake_amplitude.events) == 1
        assert output == (
            "Amplitude took the test event symban_check (device_id symban-check).\n"
            "Look for it in Amplitude: User Lookup, device symban-check.\n"
        )
        assert API_KEY not in output

    def test_a_401_points_at_the_key_or_the_eu_region(self, fake_amplitude: FakeAmplitude) -> None:
        fake_amplitude.replies.append(Reply(401))

        with pytest.raises(CommandError) as raised:
            run()

        message = str(raised.value)
        assert message == (
            "Amplitude refused the key (HTTP 401). Check AMPLITUDE_API_KEY; if the "
            "project is in the EU region, amplitude_gateway.API_URL must be "
            "https://api.eu.amplitude.com/2/httpapi."
        )
        assert API_KEY not in message

    @pytest.mark.parametrize(
        ("reply", "expected"),
        [
            (Reply(400), "Amplitude refused the event (HTTP 400)."),
            (Reply(503), "Amplitude is unavailable (HTTP 503)."),
            (Reply(200, delay=1.0), "Amplitude is unavailable (no response)."),
        ],
    )
    def test_any_other_failure_is_shown_without_the_key(
        self, fake_amplitude: FakeAmplitude, reply: Reply, expected: str
    ) -> None:
        fake_amplitude.replies.append(reply)

        with pytest.raises(CommandError) as raised:
            run()

        assert str(raised.value) == expected
        assert API_KEY not in str(raised.value)

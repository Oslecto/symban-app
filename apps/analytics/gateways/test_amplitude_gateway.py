import pytest

from apps.analytics._amplitude_helpers import FakeAmplitude, Reply
from apps.analytics.conftest import API_KEY
from apps.analytics.domain.exceptions import AnalyticsRejected, AnalyticsUnavailable
from apps.analytics.gateways import amplitude_gateway

EVENT: dict[str, object] = {"event_type": "symban_check", "device_id": "d", "insert_id": "i"}


@pytest.mark.integration
class TestSend:
    def test_posts_the_event_with_the_key_and_short_ids_allowed(
        self, fake_amplitude: FakeAmplitude
    ) -> None:
        amplitude_gateway.send(EVENT)

        assert fake_amplitude.requests == [
            {"api_key": API_KEY, "events": [EVENT], "options": {"min_id_length": 1}}
        ]
        assert fake_amplitude.headers[0]["Content-Type"] == "application/json"
        assert fake_amplitude.headers[0]["User-Agent"] == amplitude_gateway.USER_AGENT

    @pytest.mark.parametrize("status", [400, 413])
    def test_a_refused_event_is_rejected_without_the_key_or_the_body(
        self, fake_amplitude: FakeAmplitude, status: int
    ) -> None:
        fake_amplitude.replies.append(Reply(status))

        with pytest.raises(AnalyticsRejected) as raised:
            amplitude_gateway.send(EVENT)

        assert raised.value.status == status
        assert str(raised.value) == f"Amplitude refused the event (HTTP {status})."
        assert raised.value.__cause__ is None
        assert raised.value.__context__ is None

    @pytest.mark.parametrize("status", [429, 500, 503])
    def test_throttling_and_server_errors_are_worth_a_later_try(
        self, fake_amplitude: FakeAmplitude, status: int
    ) -> None:
        fake_amplitude.replies.append(Reply(status))

        with pytest.raises(AnalyticsUnavailable) as raised:
            amplitude_gateway.send(EVENT)

        assert raised.value.status == status
        assert API_KEY not in str(raised.value)

    def test_a_timeout_is_worth_a_later_try(self, fake_amplitude: FakeAmplitude) -> None:
        fake_amplitude.replies.append(Reply(200, delay=1.0))

        with pytest.raises(AnalyticsUnavailable) as raised:
            amplitude_gateway.send(EVENT)

        assert raised.value.status is None
        # Not chained: a traceback (log, Sentry) must not show urllib's error.
        assert raised.value.__suppress_context__ is True

    def test_an_unreachable_api_is_worth_a_later_try(
        self, amplitude_on: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Port 9 (discard) on loopback: nothing listens, the connection is refused.
        monkeypatch.setattr(amplitude_gateway, "API_URL", "http://127.0.0.1:9/2/httpapi")

        with pytest.raises(AnalyticsUnavailable):
            amplitude_gateway.send(EVENT)

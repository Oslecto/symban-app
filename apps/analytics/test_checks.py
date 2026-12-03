import pytest
from django.core.checks import INFO

from apps.analytics.checks import analytics_enabled


@pytest.mark.integration
class TestAnalyticsEnabledCheck:
    @pytest.mark.usefixtures("amplitude_on")
    def test_silent_when_the_key_is_set(self) -> None:
        assert analytics_enabled(None) == []

    def test_says_analytics_is_off_without_failing_a_deploy_check(self) -> None:
        # The dev settings the tests run on never have a key.
        [message] = analytics_enabled(None)

        # INFO, below the WARNING that `check --deploy --fail-level WARNING` fails on.
        assert (message.id, message.level) == ("analytics.I001", INFO)
        assert "AMPLITUDE_API_KEY" in (message.hint or "")

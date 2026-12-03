from typing import Any

import pytest

from apps.lifecycle.checks import onboarding_events_configured

URL = "https://symban.app/hooks/ig_x/"
SECRET = "symh_" + "c" * 43  # pragma: allowlist secret


def _ids(settings: Any, url: str, secret: str) -> list[str]:
    """Any: pytest-django's settings wrapper."""
    settings.ONBOARDING_EVENTS_URL = url
    settings.ONBOARDING_EVENTS_SECRET = secret
    return [message.id or "" for message in onboarding_events_configured(None)]


@pytest.mark.integration
class TestOnboardingEventsCheck:
    def test_neither_set_is_a_valid_deploy(self, settings: Any) -> None:
        assert _ids(settings, "", "") == []

    def test_both_set_is_fine(self, settings: Any) -> None:
        assert _ids(settings, URL, SECRET) == []

    @pytest.mark.parametrize(("url", "secret"), [(URL, ""), ("", SECRET)])
    def test_only_one_set_warns(self, settings: Any, url: str, secret: str) -> None:
        assert _ids(settings, url, secret) == ["lifecycle.W001"]

    def test_a_plain_http_url_warns(self, settings: Any) -> None:
        assert _ids(settings, "http://symban.app/hooks/ig_x/", SECRET) == ["lifecycle.W002"]

    def test_the_check_runs_with_deploy(self) -> None:
        from django.core.checks import registry

        assert onboarding_events_configured in registry.registry.get_checks(
            include_deployment_checks=True
        )

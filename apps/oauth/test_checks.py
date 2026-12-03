from typing import Any

import pytest
from django.core.checks import INFO

from apps.oauth.checks import oauth_enabled


@pytest.mark.integration
class TestOAuthEnabledCheck:
    def test_silent_with_a_public_base_url(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://kanban.example.com"

        assert oauth_enabled(None) == []

    def test_says_oauth_is_off_without_one_without_failing_a_deploy_check(
        self, settings: Any
    ) -> None:
        settings.PUBLIC_BASE_URL = ""

        [message] = oauth_enabled(None)

        # INFO, below the WARNING that `check --deploy --fail-level WARNING` fails on.
        assert (message.id, message.level) == ("oauth.I001", INFO)
        assert "PUBLIC_BASE_URL" in (message.hint or "")

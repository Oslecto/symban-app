from typing import Any

import pytest
from django.core.checks import INFO

from apps.accounts.checks import email_enabled


@pytest.mark.integration
class TestEmailEnabledCheck:
    def test_silent_when_email_is_configured(self, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://symban.app"

        assert email_enabled(None) == []

    def test_says_password_reset_is_off_without_failing_a_deploy_check(self, settings: Any) -> None:
        settings.MAILERS = {}

        [message] = email_enabled(None)

        # INFO, below the WARNING that `check --deploy --fail-level WARNING` fails on.
        assert (message.id, message.level) == ("accounts.I001", INFO)
        assert "EMAIL_HOST_PASSWORD" in (message.hint or "")
        assert "DEFAULT_FROM_EMAIL" in (message.hint or "")

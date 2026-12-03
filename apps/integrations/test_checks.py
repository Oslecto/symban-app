from typing import Any

import pytest
from django.core.checks import INFO

from apps.integrations._email_helpers import INBOUND_SETTINGS
from apps.integrations.checks import email_receiving_enabled


# Any: pytest-django's `settings` fixture (a SettingsWrapper it does not export).
@pytest.mark.unit
class TestEmailReceivingCheck:
    def test_silent_when_both_variables_are_set(self, settings: Any) -> None:
        for name, value in INBOUND_SETTINGS.items():
            setattr(settings, name, value)

        assert email_receiving_enabled(None) == []

    def test_says_email_to_a_board_is_off_without_failing_a_deploy_check(
        self, settings: Any
    ) -> None:
        settings.RESEND_INBOUND_API_KEY = ""

        [message] = email_receiving_enabled(None)

        # INFO, below the WARNING that `check --deploy --fail-level WARNING` fails on.
        assert (message.id, message.level) == ("integrations.I001", INFO)
        assert "RESEND_INBOUND_API_KEY" in (message.hint or "")
        assert "RESEND_INBOUND_WEBHOOK_SECRET" in (message.hint or "")

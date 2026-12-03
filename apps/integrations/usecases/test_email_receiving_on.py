import pytest
from django.test import override_settings

from apps.integrations._email_helpers import INBOUND_SETTINGS
from apps.integrations.usecases import email_receiving_on


@pytest.mark.integration
class TestEmailReceivingOn:
    def test_true_with_both_resend_inbound_settings(self) -> None:
        with override_settings(**INBOUND_SETTINGS):
            assert email_receiving_on.execute() is True

    @pytest.mark.parametrize("missing", sorted(INBOUND_SETTINGS))
    def test_false_without_either(self, missing: str) -> None:
        with override_settings(**{**INBOUND_SETTINGS, missing: ""}):
            assert email_receiving_on.execute() is False

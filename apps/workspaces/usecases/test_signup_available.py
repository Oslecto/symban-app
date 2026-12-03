from typing import Any

import pytest
from django.conf import settings as django_settings

from apps.workspaces._signup_helpers import open_signup_settings
from apps.workspaces.usecases import signup_available


@pytest.mark.integration
class TestSignupAvailable:
    def test_open_with_the_switch_email_and_turnstile(self, settings: Any) -> None:
        open_signup_settings(settings)

        assert signup_available.execute() is True

    @pytest.mark.parametrize(
        ("setting", "value"),
        [
            # Off by default, whatever else is set up.
            ("SIGNUP_ENABLED", False),
            # No email can carry the link.
            ("PUBLIC_BASE_URL", ""),
            # No bot check: the request would fail closed every time.
            ("TURNSTILE_SITE_KEY", ""),
            ("TURNSTILE_SECRET_KEY", ""),
        ],
    )
    def test_closed_without_any_of_them(self, settings: Any, setting: str, value: object) -> None:
        open_signup_settings(settings)
        setattr(settings, setting, value)

        assert signup_available.execute() is False

    def test_off_by_default(self) -> None:
        assert django_settings.SIGNUP_ENABLED is False

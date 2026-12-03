from typing import Any

import pytest

from apps.workspaces.usecases import invitations_available


@pytest.mark.integration
@pytest.mark.parametrize(
    ("enabled", "public_url", "expected"),
    [
        (True, "https://symban.example", True),
        # Off until K143, whatever the email setup.
        (False, "https://symban.example", False),
        # On, but no email can carry a link.
        (True, "", False),
    ],
)
def test_needs_the_switch_and_email(
    settings: Any, enabled: bool, public_url: str, expected: bool
) -> None:
    settings.INVITATIONS_ENABLED = enabled
    settings.PUBLIC_BASE_URL = public_url

    assert invitations_available.execute() is expected

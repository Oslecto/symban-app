import pytest

from apps.accounts.domain.durations import duration_text


@pytest.mark.unit
@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (3600, "1 hour"),
        (7200, "2 hours"),
        (86400, "1 day"),
        (3 * 86400, "3 days"),
        (1800, "30 minutes"),
        (60, "1 minute"),
        (90, "1 minute"),
        (30, "1 minute"),
    ],
)
def test_duration_text(seconds: int, text: str) -> None:
    assert duration_text(seconds) == text

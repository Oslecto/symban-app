import pytest
from django.core.cache import caches


@pytest.fixture(autouse=True)
def fresh_account_rate_limits() -> None:
    """Confirmation and password-attempt counters are per process. A test
    starts from zero so one address is not still at its hour."""
    caches["ratelimit"].clear()

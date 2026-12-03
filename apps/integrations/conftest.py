from collections.abc import Iterator

import pytest
from django_q.conf import Conf


@pytest.fixture(autouse=True)
def queue_jobs_instead_of_running_them(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Dev settings run django-q jobs inline (`sync`). Here an accepted
    delivery's job must land in the queue, so tests decide when the worker
    runs (as apps/dispatches/conftest.py does)."""
    monkeypatch.setattr(Conf, "SYNC", False)
    yield


@pytest.fixture(autouse=True)
def fresh_rate_limits() -> Iterator[None]:
    """The public forms' counters (K135.2) live in a per-process memory
    cache in tests: each test starts from zero."""
    from django.core.cache import caches

    caches["ratelimit"].clear()
    yield
    caches["ratelimit"].clear()

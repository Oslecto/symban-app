from collections.abc import Iterator
from typing import Any

import pytest
from django_q.conf import Conf

from apps.analytics._amplitude_helpers import FakeAmplitude, serving
from apps.analytics.gateways import amplitude_gateway

API_KEY = "amp_test_key_k206"  # pragma: allowlist secret


@pytest.fixture(autouse=True)
def queue_jobs_instead_of_running_them(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Dev settings run django-q jobs inline (`sync`). Here a job must land
    in the queue, so tests can assert it was enqueued and decide when the
    worker runs, and no test POSTs to Amplitude by accident."""
    monkeypatch.setattr(Conf, "SYNC", False)
    yield


@pytest.fixture
def amplitude_on(settings: Any) -> str:
    """Analytics on, as in production with the key set. Any: pytest-django's
    settings wrapper is untyped."""
    settings.AMPLITUDE_API_KEY = API_KEY
    return API_KEY


@pytest.fixture
def fake_amplitude(amplitude_on: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeAmplitude]:
    """Analytics on, pointed at a local stand-in for Amplitude with a short
    timeout: nothing leaves the machine."""
    with serving() as fake:
        monkeypatch.setattr(amplitude_gateway, "API_URL", fake.url)
        monkeypatch.setattr(amplitude_gateway, "TIMEOUT_SECONDS", 0.5)
        yield fake

from collections.abc import Callable, Iterator

import pytest
from django_q.conf import Conf

from apps.dispatches._dispatch_helpers import FakeWebhook
from apps.dispatches.domain.outcomes import HttpResponse, NoResponse
from apps.dispatches.gateways import webhook_gateway


@pytest.fixture(autouse=True)
def queue_jobs_instead_of_running_them(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Dev settings run django-q jobs inline (`sync`). Here a job must land
    in the queue, so tests can assert it was enqueued and decide when the
    worker runs, and no test POSTs to a real webhook by accident."""
    monkeypatch.setattr(Conf, "SYNC", False)
    yield


@pytest.fixture(autouse=True)
def dns(fake_dns: dict[str, list[str]]) -> dict[str, list[str]]:
    """Every send resolves the webhook host first (resolve_webhook_address):
    no test here may hit the real resolver. Unknown hosts resolve to
    apps.conftest.PUBLIC_ADDRESS; set `dns[host]` to point one elsewhere."""
    return fake_dns


@pytest.fixture
def fake_webhook(monkeypatch: pytest.MonkeyPatch) -> Callable[..., FakeWebhook]:
    """Replaces the outbound POST with a FakeWebhook answering `responses`
    in order."""

    def install(*responses: HttpResponse | NoResponse) -> FakeWebhook:
        fake = FakeWebhook(list(responses))
        monkeypatch.setattr(webhook_gateway, "post", fake)
        return fake

    return install

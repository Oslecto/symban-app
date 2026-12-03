import logging
from uuid import uuid4

import pytest
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.dispatches import worker
from apps.dispatches._dispatch_helpers import agent_with_webhook
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.outcomes import HttpResponse, NoResponse
from apps.dispatches.gateways import webhook_gateway
from apps.dispatches.models import WebhookDelivery
from apps.dispatches.usecases import dispatch_to_agent
from apps.tasks.factories import TaskFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestDeliverWebhook:
    def test_replay_of_the_job_posts_once(
        self,
        monkeypatch: pytest.MonkeyPatch,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        task = TaskFactory.create()
        agent = agent_with_webhook(task)
        with django_capture_on_commit_callbacks(execute=True):
            dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, task.id)
        posts: list[bytes] = []

        def post(
            url: str, address: str, body: bytes, headers: dict[str, str]
        ) -> HttpResponse | NoResponse:
            posts.append(body)
            return HttpResponse(200)

        monkeypatch.setattr(webhook_gateway, "post", post)

        worker.deliver_webhook(str(dispatch_id))
        worker.deliver_webhook(str(dispatch_id))

        assert len(posts) == 1
        row = WebhookDelivery.objects.get(dispatch_id=dispatch_id)
        assert (row.status, row.attempts) == ("delivered", 1)

    def test_a_job_for_a_dispatch_that_is_gone_is_discarded_with_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        missing = uuid4()

        with caplog.at_level(logging.WARNING, logger="apps.dispatches.worker"):
            worker.deliver_webhook(str(missing))

        assert [r.getMessage() for r in caplog.records] == [
            f"deliver_webhook: dispatch {missing} not found; job discarded."
        ]

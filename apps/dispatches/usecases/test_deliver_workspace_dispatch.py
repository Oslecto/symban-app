"""deliver_dispatch on a workspace webhook delivery (K31.5.1): same claim,
signing, SSRF check, DNS pinning and backoff as a direct delivery, but to
the workspace webhook, and a failure only marks the webhook's health:
no agent is ever put in error on the task for it."""

import json
from collections.abc import Callable
from uuid import UUID

import pytest
from django.db.models import QuerySet
from django_q.models import Schedule
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.actors import Actor
from apps.conftest import PUBLIC_ADDRESS
from apps.dispatches._dispatch_helpers import FakeWebhook, agent_with_webhook
from apps.dispatches.domain.outcomes import MAX_ATTEMPTS, HttpResponse, NoResponse
from apps.dispatches.domain.redaction import REDACTED
from apps.dispatches.domain.signing import verify_signature
from apps.dispatches.factories import WorkspaceWebhookFactory
from apps.dispatches.gateways import delivery_gateway, queue_gateway
from apps.dispatches.models import WebhookDelivery, WorkspaceWebhook
from apps.dispatches.usecases import deliver_dispatch
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.models import TaskAssignee
from apps.tasks.usecases import assign_task, set_agent_status
from apps.workspaces.factories import a_person


def _retries() -> "QuerySet[Schedule]":
    """The delivery retries this module schedules. Other apps schedule jobs
    of their own (K107: the daily OAuth sweep, written by a migration), so
    the tests look at retries only."""
    return Schedule.objects.filter(func=queue_gateway.DELIVER)


MANAGER_SECRET = "whsec_" + "w" * 43  # pragma: allowlist secret
AUTHORIZATION = "Bearer mgr-" + "q" * 32  # pragma: allowlist secret


class Routed:
    """A worker assigned and working on a task, the manager assigned too,
    and one queued manager delivery about the worker's assignment."""

    def __init__(self, capture: DjangoCaptureOnCommitCallbacks) -> None:
        task = TaskFactory.create()
        self.task_id = task.pk
        workspace = task.column.board.workspace
        self.worker = agent_with_webhook(task)
        self.subscription = WorkspaceWebhookFactory.create(
            workspace=workspace,
            enabled=True,
            url="https://manager.example/route",
            secret=MANAGER_SECRET,
            authorization=AUTHORIZATION,
        )
        self.manager = self.subscription.manager_agent
        with capture(execute=True):
            assign_task.execute(
                workspace.pk,
                task.pk,
                Actor.agent(self.manager.pk),
                actor=Actor.agent(self.manager.pk),
            )
            set_agent_status.execute(Actor.agent(self.manager.pk), task.pk, AgentStatus.WORKING)
            assign_task.execute(
                workspace.pk, task.pk, Actor.agent(self.worker.pk), actor=a_person()
            )
            set_agent_status.execute(Actor.agent(self.worker.pk), task.pk, AgentStatus.WORKING)
        # The worker's status change is published too (K31.5.2); these
        # tests follow the assignment's delivery.
        [row] = WebhookDelivery.objects.filter(event="task.assigned")
        self.dispatch_id: UUID = row.dispatch_id
        self.entries_before = len(timeline(task.pk))

    def row(self) -> WebhookDelivery:
        return WebhookDelivery.objects.get(dispatch_id=self.dispatch_id)

    def health(self) -> WorkspaceWebhook:
        return WorkspaceWebhook.objects.get(pk=self.subscription.pk)

    def statuses(self) -> dict[int | None, str]:
        rows = TaskAssignee.objects.filter(task_id=self.task_id)
        return {row.agent_id: row.agent_status for row in rows}

    def assert_no_agent_touched(self) -> None:
        assert self.statuses() == {self.manager.pk: "working", self.worker.pk: "working"}
        assert len(timeline(self.task_id)) == self.entries_before


@pytest.fixture
def routed(django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks) -> Routed:
    return Routed(django_capture_on_commit_callbacks)


@pytest.mark.integration
@pytest.mark.django_db
class TestDeliverToWorkspaceWebhook:
    def test_posts_to_the_workspace_webhook_signed_with_its_secret(
        self, routed: Routed, fake_webhook: Callable[..., FakeWebhook]
    ) -> None:
        fake = fake_webhook(HttpResponse(200))

        deliver_dispatch.execute(routed.dispatch_id)

        ((url, body, headers),) = fake.calls
        assert url == "https://manager.example/route"
        assert fake.addresses == [PUBLIC_ADDRESS]
        assert json.loads(body) == routed.row().payload
        assert json.loads(body)["version"] == 2
        assert headers["X-Symban-Event"] == "task.assigned"
        assert headers["X-Symban-Dispatch-Id"] == str(routed.dispatch_id)
        assert headers["Authorization"] == AUTHORIZATION
        timestamp = headers["X-Symban-Timestamp"]
        assert verify_signature(
            MANAGER_SECRET, headers["X-Symban-Signature"], timestamp, body, now=int(timestamp)
        )
        assert routed.row().status == "delivered"
        health = routed.health()
        assert (health.health, health.last_status_code, health.last_error) == ("healthy", 200, "")
        assert health.last_success_at is not None

    def test_a_5xx_is_retried_and_only_the_webhook_health_says_so(
        self,
        routed: Routed,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        fake_webhook(HttpResponse(503))

        with django_capture_on_commit_callbacks(execute=True):
            deliver_dispatch.execute(routed.dispatch_id)

        row = routed.row()
        assert (row.status, row.attempts, row.last_status_code) == ("pending", 1, 503)
        assert _retries().count() == 1
        health = routed.health()
        assert (health.health, health.last_status_code, health.last_error) == (
            "failing",
            503,
            "HTTP 503",
        )
        assert health.last_failure_at is not None
        routed.assert_no_agent_touched()

    def test_the_retry_delivers_and_heals_the_webhook(
        self, routed: Routed, fake_webhook: Callable[..., FakeWebhook]
    ) -> None:
        fake = fake_webhook(HttpResponse(503), HttpResponse(204))

        deliver_dispatch.execute(routed.dispatch_id)
        deliver_dispatch.execute(routed.dispatch_id)

        assert len(fake.calls) == 2
        assert (routed.row().status, routed.health().health) == ("delivered", "healthy")

    def test_a_401_fails_at_once_without_putting_any_agent_in_error(
        self,
        routed: Routed,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        fake = fake_webhook(HttpResponse(401))

        with django_capture_on_commit_callbacks(execute=True):
            deliver_dispatch.execute(routed.dispatch_id)
            deliver_dispatch.execute(routed.dispatch_id)

        assert len(fake.calls) == 1
        row = routed.row()
        assert (row.status, row.attempts, row.last_status_code) == ("failed", 1, 401)
        assert not _retries().exists()
        assert (routed.health().health, routed.health().last_status_code) == ("failing", 401)
        routed.assert_no_agent_touched()

    def test_giving_up_marks_only_the_webhook(
        self, routed: Routed, fake_webhook: Callable[..., FakeWebhook]
    ) -> None:
        fake_webhook(*[NoResponse("Connection refused")] * MAX_ATTEMPTS)

        for _ in range(MAX_ATTEMPTS):
            deliver_dispatch.execute(routed.dispatch_id)

        assert (routed.row().status, routed.row().attempts) == ("failed", MAX_ATTEMPTS)
        assert routed.health().health == "failing"
        routed.assert_no_agent_touched()

    def test_a_host_that_now_resolves_privately_is_never_posted_to(
        self,
        routed: Routed,
        fake_webhook: Callable[..., FakeWebhook],
        dns: dict[str, list[str]],
    ) -> None:
        dns["manager.example"] = ["10.0.0.5"]
        fake = fake_webhook()

        deliver_dispatch.execute(routed.dispatch_id)

        assert fake.calls == []
        assert routed.row().status == "failed"
        assert routed.health().health == "failing"
        routed.assert_no_agent_touched()

    def test_secrets_echoed_in_an_error_never_reach_the_row_or_the_health(
        self, routed: Routed, fake_webhook: Callable[..., FakeWebhook]
    ) -> None:
        token = AUTHORIZATION.split(" ", 1)[1]
        fake_webhook(NoResponse(f"No response: {MANAGER_SECRET} / {token}"))

        deliver_dispatch.execute(routed.dispatch_id)

        expected = f"No response: {REDACTED} / {REDACTED}"
        assert (routed.row().last_error, routed.health().last_error) == (expected, expected)

    def test_a_concurrent_job_that_read_the_row_before_the_claim_does_nothing(
        self, routed: Routed, fake_webhook: Callable[..., FakeWebhook]
    ) -> None:
        stale = delivery_gateway.find(routed.dispatch_id)
        assert stale is not None
        fake = fake_webhook(HttpResponse(200))
        deliver_dispatch.execute(routed.dispatch_id)

        # The second worker read "pending, 0 attempts" before the first claimed.
        assert delivery_gateway.claim_attempt(stale.pk, stale.attempts) is False
        deliver_dispatch.execute(routed.dispatch_id)

        assert len(fake.calls) == 1
        assert routed.row().attempts == 1

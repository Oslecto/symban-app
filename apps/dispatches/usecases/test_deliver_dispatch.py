import json
import logging
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from django.db.models import QuerySet
from django.utils import timezone
from django_q.models import OrmQ, Schedule
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.usecases import set_agent_webhook
from apps.boards.domain.links import board_path, card_path
from apps.conftest import PUBLIC_ADDRESS
from apps.dispatches._dispatch_helpers import TEST_SECRET, FakeWebhook, agent_with_webhook
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.exceptions import DispatchNotFound
from apps.dispatches.domain.outcomes import (
    MAX_ATTEMPTS,
    RETRY_DELAYS,
    HttpResponse,
    NoResponse,
)
from apps.dispatches.domain.signing import signature_header, verify_signature
from apps.dispatches.gateways import delivery_gateway, queue_gateway
from apps.dispatches.models import WebhookDelivery
from apps.dispatches.usecases import deliver_dispatch, dispatch_to_agent
from apps.tasks._activity_helpers import timeline
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.models import TaskAssignee
from core.canonical import public_url


def _retries() -> "QuerySet[Schedule]":
    """The delivery retries this module schedules. Other apps schedule jobs
    of their own (K107: the daily OAuth sweep, written by a migration), so
    the tests look at retries only."""
    return Schedule.objects.filter(func=queue_gateway.DELIVER)


def _assigned_dispatch(
    capture: DjangoCaptureOnCommitCallbacks,
) -> tuple[UUID, TaskAssignee]:
    task = TaskFactory.create()
    agent = agent_with_webhook(task)
    assignee = TaskAssignee.objects.create(task=task, agent=agent, agent_status="working")
    with capture(execute=True):
        dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, task.id)
    return dispatch_id, assignee


def _row(dispatch_id: UUID) -> WebhookDelivery:
    return WebhookDelivery.objects.get(dispatch_id=dispatch_id)


@pytest.mark.integration
@pytest.mark.django_db
class TestDeliverDispatch:
    def test_posts_the_stored_payload_signed_with_the_agents_secret(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        fake = fake_webhook(HttpResponse(200))

        deliver_dispatch.execute(dispatch_id)

        ((url, body, headers),) = fake.calls
        assert url == "https://agent.example/hook"
        assert fake.addresses == [PUBLIC_ADDRESS]
        assert json.loads(body) == _row(dispatch_id).payload
        assert headers["X-Symban-Event"] == "task.assigned"
        assert headers["X-Symban-Dispatch-Id"] == str(dispatch_id)
        assert headers["Content-Type"] == "application/json"
        timestamp = headers["X-Symban-Timestamp"]
        assert verify_signature(
            TEST_SECRET, headers["X-Symban-Signature"], timestamp, body, now=int(timestamp)
        )
        row = _row(dispatch_id)
        assert (row.status, row.attempts, row.last_status_code) == ("delivered", 1, 200)
        assert row.delivered_at is not None

    def test_replay_after_success_never_posts_again(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        fake = fake_webhook(HttpResponse(204))

        deliver_dispatch.execute(dispatch_id)
        deliver_dispatch.execute(dispatch_id)

        assert len(fake.calls) == 1
        assert (_row(dispatch_id).status, _row(dispatch_id).attempts) == ("delivered", 1)

    def test_a_job_whose_attempt_is_already_claimed_does_nothing(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        WebhookDelivery.objects.filter(dispatch_id=dispatch_id).update(status="sending")
        fake = fake_webhook()

        deliver_dispatch.execute(dispatch_id)

        assert fake.calls == []
        assert _row(dispatch_id).attempts == 0

    def test_replay_resends_a_sending_row_left_stale_by_a_killed_worker(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        # The worker claimed attempt 1, then died mid-POST (SIGKILL): the row
        # sits in "sending" well past the HTTP timeout.
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        long_ago = timezone.now() - deliver_dispatch.STALE_SENDING_AFTER - timedelta(seconds=1)
        WebhookDelivery.objects.filter(dispatch_id=dispatch_id).update(
            status="sending", attempts=1, updated_at=long_ago
        )
        fake = fake_webhook(HttpResponse(200))

        deliver_dispatch.execute(dispatch_id)
        deliver_dispatch.execute(dispatch_id)

        assert [call[2]["X-Symban-Dispatch-Id"] for call in fake.calls] == [str(dispatch_id)]
        row = _row(dispatch_id)
        assert (row.status, row.attempts, row.last_status_code) == ("delivered", 2, 200)

    def test_a_fresh_sending_row_is_left_to_the_worker_sending_it(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        just_now = timezone.now() - deliver_dispatch.STALE_SENDING_AFTER + timedelta(seconds=5)
        WebhookDelivery.objects.filter(dispatch_id=dispatch_id).update(
            status="sending", attempts=1, updated_at=just_now
        )
        fake = fake_webhook()

        deliver_dispatch.execute(dispatch_id)

        assert fake.calls == []
        assert (_row(dispatch_id).status, _row(dispatch_id).attempts) == ("sending", 1)

    def test_a_concurrent_job_that_read_the_row_before_the_claim_does_nothing(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        monkeypatch: pytest.MonkeyPatch,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        fake = fake_webhook()
        real_find = delivery_gateway.find

        def find_then_lose_the_race(key: UUID) -> WebhookDelivery | None:
            stale = real_find(key)
            assert stale is not None
            # Another worker claims the same attempt between our read and claim.
            assert delivery_gateway.claim_attempt(stale.pk, stale.attempts)
            return stale

        monkeypatch.setattr(delivery_gateway, "find", find_then_lose_the_race)

        deliver_dispatch.execute(dispatch_id)

        assert fake.calls == []
        assert (_row(dispatch_id).status, _row(dispatch_id).attempts) == ("sending", 1)

    @pytest.mark.parametrize(
        "response", [HttpResponse(503), HttpResponse(429), NoResponse("Timed out")]
    )
    def test_a_transient_failure_schedules_a_retry_after_the_first_delay(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        response: HttpResponse | NoResponse,
    ) -> None:
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        fake_webhook(response)
        before = timezone.now()

        with django_capture_on_commit_callbacks(execute=True):
            deliver_dispatch.execute(dispatch_id)

        row = _row(dispatch_id)
        assert (row.status, row.attempts) == ("pending", 1)
        assert row.last_error in ("HTTP 503", "HTTP 429", "Timed out")
        assert row.next_attempt_at is not None
        expected = before + timedelta(seconds=RETRY_DELAYS[0])
        assert expected <= row.next_attempt_at <= expected + timedelta(seconds=5)
        (retry,) = _retries()
        assert (retry.func, retry.args, retry.schedule_type) == (
            "apps.dispatches.worker.deliver_webhook",
            repr((str(dispatch_id),)),
            Schedule.ONCE,
        )
        assert retry.next_run == row.next_attempt_at
        assignee.refresh_from_db()
        assert assignee.agent_status == "working"

    def test_the_retry_job_delivers_on_its_second_attempt(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        fake = fake_webhook(HttpResponse(500), HttpResponse(200))

        with django_capture_on_commit_callbacks(execute=True):
            deliver_dispatch.execute(dispatch_id)
        deliver_dispatch.execute(dispatch_id)

        assert [call[2]["X-Symban-Dispatch-Id"] for call in fake.calls] == [str(dispatch_id)] * 2
        assert fake.calls[0][1] == fake.calls[1][1]
        row = _row(dispatch_id)
        assert (row.status, row.attempts, row.last_status_code) == ("delivered", 2, 200)

    def test_a_4xx_fails_at_once_and_marks_the_agent_in_error_on_the_task(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        fake = fake_webhook(HttpResponse(410))

        with django_capture_on_commit_callbacks(execute=True):
            deliver_dispatch.execute(dispatch_id)
        deliver_dispatch.execute(dispatch_id)

        assert len(fake.calls) == 1
        row = _row(dispatch_id)
        assert (row.status, row.attempts, row.last_status_code) == ("failed", 1, 410)
        assert row.last_error == "HTTP 410: the agent refused the webhook."
        assert not _retries().exists()
        assignee.refresh_from_db()
        assert assignee.agent_status == "error"

    def test_a_failure_tells_the_timeline_why_the_agent_is_in_error(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        assert assignee.agent is not None
        fake_webhook(HttpResponse(410))

        for _ in range(2):
            deliver_dispatch.execute(dispatch_id)

        assert timeline(assignee.task_id) == [
            (
                "status_changed",
                None,
                "HTTP 410: the agent refused the webhook.",
                {
                    "agent": {"id": assignee.agent_id, "name": assignee.agent.name},
                    "from": "working",
                    "to": "error",
                },
            )
        ]

    def test_an_agent_already_in_error_gets_no_new_entry(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        TaskAssignee.objects.filter(pk=assignee.pk).update(agent_status="error")
        fake_webhook(HttpResponse(410))

        deliver_dispatch.execute(dispatch_id)

        assert timeline(assignee.task_id) == []

    def test_gives_up_after_the_last_attempt(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        fake = fake_webhook(*[NoResponse("Connection refused")] * MAX_ATTEMPTS)

        for _ in range(MAX_ATTEMPTS + 1):
            deliver_dispatch.execute(dispatch_id)

        assert len(fake.calls) == MAX_ATTEMPTS
        row = _row(dispatch_id)
        assert (row.status, row.attempts) == ("failed", MAX_ATTEMPTS)
        assert row.last_error == f"Connection refused (gave up after {MAX_ATTEMPTS} attempts)"
        assignee.refresh_from_db()
        assert assignee.agent_status == "error"

    def test_an_agent_without_a_webhook_url_fails_without_posting_or_erroring_the_task(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        # The URL was removed after the dispatch was queued. An agent without
        # a webhook is normal (it polls over MCP, or a manager routes for it):
        # the delivery fails, the agent's status on the task does not move.
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        assert assignee.agent is not None
        type(assignee.agent).objects.filter(pk=assignee.agent.pk).update(webhook_url="")
        fake = fake_webhook()

        deliver_dispatch.execute(dispatch_id)

        assert fake.calls == []
        row = _row(dispatch_id)
        assert (row.status, row.last_error) == ("failed", "The agent has no webhook URL.")
        assignee.refresh_from_db()
        assert assignee.agent_status == "working"
        assert timeline(assignee.task_id) == []

    def test_connects_to_the_address_checked_right_before_the_send(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        dns: dict[str, list[str]],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        # Public when the URL was saved; the name is re-resolved on send.
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        dns["agent.example"] = ["93.184.215.99", "93.184.215.98"]
        fake = fake_webhook(HttpResponse(200))

        deliver_dispatch.execute(dispatch_id)

        assert fake.addresses == ["93.184.215.99"]
        assert fake.calls[0][0] == "https://agent.example/hook"

    @pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "10.0.0.1"])
    def test_replay_never_sends_to_a_host_that_now_resolves_to_a_non_public_address(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        dns: dict[str, list[str]],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        address: str,
    ) -> None:
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        dns["agent.example"] = [address]
        fake = fake_webhook(HttpResponse(200), HttpResponse(200))

        with django_capture_on_commit_callbacks(execute=True):
            deliver_dispatch.execute(dispatch_id)
            deliver_dispatch.execute(dispatch_id)

        assert fake.calls == []
        row = _row(dispatch_id)
        assert (row.status, row.attempts, row.last_status_code) == ("failed", 1, None)
        assert row.last_error == (
            "Not sent: Webhook URL must point to a public host; "
            "local, private and link-local addresses are refused."
        )
        assert not _retries().exists()
        assignee.refresh_from_db()
        assert assignee.agent_status == "error"

    def test_an_unresolvable_host_is_retried_like_no_response(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        dns: dict[str, list[str]],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        dns["agent.example"] = []
        fake = fake_webhook(HttpResponse(200))

        with django_capture_on_commit_callbacks(execute=True):
            deliver_dispatch.execute(dispatch_id)

        assert fake.calls == []
        row = _row(dispatch_id)
        assert (row.status, row.attempts) == ("pending", 1)
        assert row.last_error == "Webhook host could not be resolved; check the URL."
        assert _retries().count() == 1

    def test_a_failed_test_dispatch_touches_no_task(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        agent = agent_with_webhook()
        with django_capture_on_commit_callbacks(execute=True):
            dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TEST, None)
        fake_webhook(HttpResponse(401))

        deliver_dispatch.execute(dispatch_id)

        row = _row(dispatch_id)
        assert (row.status, row.task_id, row.last_status_code) == ("failed", None, 401)
        assert not TaskAssignee.objects.exists()

    def test_an_unknown_dispatch_raises(self) -> None:
        with pytest.raises(DispatchNotFound):
            deliver_dispatch.execute(uuid4())


# A made-up receiver credential for tests only.
AUTHORIZATION = "Bearer grok-" + "t" * 32  # pragma: allowlist secret


def _with_authorization(assignee: TaskAssignee, authorization: str) -> None:
    """Set the agent's Authorization the way a person does: through the use
    case, next to the URL it already has."""
    agent = assignee.agent
    assert agent is not None
    set_agent_webhook.execute(agent.workspace_id, agent.id, agent.webhook_url, authorization)


@pytest.mark.integration
@pytest.mark.django_db
class TestAuthorizationHeader:
    def test_sends_the_stored_value_as_is(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        _with_authorization(assignee, AUTHORIZATION)
        fake = fake_webhook(HttpResponse(200))

        deliver_dispatch.execute(dispatch_id)

        ((_, _, headers),) = fake.calls
        assert headers["Authorization"] == AUTHORIZATION

    def test_sends_no_authorization_header_when_none_is_stored(
        self,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, _ = _assigned_dispatch(django_capture_on_commit_callbacks)
        fake = fake_webhook(HttpResponse(200))

        deliver_dispatch.execute(dispatch_id)

        ((_, _, headers),) = fake.calls
        assert set(headers) == {
            "Content-Type",
            "User-Agent",
            "X-Symban-Event",
            "X-Symban-Dispatch-Id",
            "X-Symban-Timestamp",
            "X-Symban-Signature",
        }

    @pytest.mark.parametrize("authorization", ["", AUTHORIZATION])
    def test_the_signature_covers_only_the_timestamp_and_body(
        self,
        authorization: str,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        _with_authorization(assignee, authorization)
        fake = fake_webhook(HttpResponse(200))

        deliver_dispatch.execute(dispatch_id)

        ((_, body, headers),) = fake.calls
        timestamp = int(headers["X-Symban-Timestamp"])
        assert headers["X-Symban-Signature"] == signature_header(TEST_SECRET, timestamp, body)

    def test_a_refused_credential_never_reaches_the_row_the_timeline_or_the_log(
        self,
        caplog: pytest.LogCaptureFixture,
        fake_webhook: Callable[..., FakeWebhook],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        # The case #118 is about: the receiver answers 401 to the credential.
        dispatch_id, assignee = _assigned_dispatch(django_capture_on_commit_callbacks)
        _with_authorization(assignee, AUTHORIZATION)
        fake_webhook(HttpResponse(401))

        with caplog.at_level(logging.DEBUG):
            deliver_dispatch.execute(dispatch_id)

        row = _row(dispatch_id)
        assert (row.status, row.last_status_code) == ("failed", 401)
        assert AUTHORIZATION not in json.dumps(row.payload) + row.last_error
        assert all(AUTHORIZATION not in str(entry) for entry in timeline(assignee.task_id))
        assert AUTHORIZATION not in caplog.text


@pytest.mark.integration
@pytest.mark.django_db
class TestDispatchToAgent:
    def test_the_payload_carries_a_mermaid_description_as_written(self) -> None:
        # K356: diagrams are drawn in the browser only; the webhook sends the text.
        description = "```mermaid\ngraph TD\n  A[<b>Start</b>] --> B\n```\n"
        task = TaskFactory.create(description=description)
        agent = agent_with_webhook(task)

        dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, task.id)

        assert _row(dispatch_id).payload["task"]["description"] == description

    def test_stores_the_payload_and_enqueues_one_job_after_commit(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        task = TaskFactory.create(title="Write tests", description="All of them")
        agent = agent_with_webhook(task)

        with django_capture_on_commit_callbacks() as callbacks:
            dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, task.id)
        assert not OrmQ.objects.exists(), "enqueued before the commit"
        for callback in callbacks:
            callback()

        row = _row(dispatch_id)
        assert (row.agent_id, row.task_id, row.event, row.status) == (
            agent.id,
            task.id,
            "task.assigned",
            "pending",
        )
        board = task.column.board
        assert row.payload == {
            "event": "task.assigned",
            "dispatch_id": str(dispatch_id),
            "created_at": row.payload["created_at"],
            "agent": {"id": agent.id, "name": agent.name},
            "board": {
                "id": board.id,
                "name": board.name,
                "url": public_url(board_path(board.id, board.name)),
            },
            "task": {
                "id": task.id,
                "title": "Write tests",
                "description": "All of them",
                "column": {"id": task.column_id, "name": task.column.name},
                "position": task.position,
                "url": public_url(card_path(board.id, board.name, task.id, task.key, task.title)),
            },
            "activity": None,
            "mcp": {"tool": "get_task", "arguments": {"task_id": task.id}},
        }
        (job,) = OrmQ.objects.all()
        assert job.task["func"] == "apps.dispatches.worker.deliver_webhook"
        assert job.task["args"] == (str(dispatch_id),)

    def test_a_test_dispatch_has_no_task(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        agent = agent_with_webhook()

        with django_capture_on_commit_callbacks(execute=True):
            dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TEST, None)

        row = _row(dispatch_id)
        assert (row.event, row.task_id) == ("test", None)
        assert (row.payload["task"], row.payload["board"], row.payload["mcp"]) == (None, None, None)
        assert OrmQ.objects.count() == 1

    def test_rejects_an_unknown_agent_or_task_and_stores_nothing(self) -> None:
        task = TaskFactory.create()
        agent = agent_with_webhook(task)

        with pytest.raises(AgentNotFound):
            dispatch_to_agent.execute(agent.id + 1000, DispatchEvent.TASK_ASSIGNED, task.id)
        with pytest.raises(TaskNotFound):
            dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, task.id + 1000)

        assert not WebhookDelivery.objects.exists()

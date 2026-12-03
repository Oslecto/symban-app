"""An archived board fires nothing (K157.3): no new dispatch to its
agents, its pending deliveries closed as failed, and a worker that picks
one up closes it without sending. Its agents stay as they are."""

from collections.abc import Callable
from typing import TYPE_CHECKING

import pytest
from django.db import transaction
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.models import Agent
from apps.boards.domain.exceptions import BoardArchived
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_gateway
from apps.boards.usecases import update_board
from apps.dispatches._dispatch_helpers import FakeWebhook, agent_with_webhook
from apps.dispatches._routing_helpers import Workspace
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.outcomes import HttpResponse
from apps.dispatches.domain.statuses import BOARD_ARCHIVED
from apps.dispatches.models import WebhookDelivery
from apps.dispatches.usecases import (
    close_board_deliveries,
    deliver_dispatch,
    dispatch_to_agent,
    trigger_agents,
)
from apps.tasks.factories import TaskFactory
from apps.tasks.models import TaskAssignee
from apps.tasks.usecases import list_activity
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.tasks.models import Task


def _archive(board_id: int) -> None:
    assert board_gateway.set_archived(board_id, a_person())


def _statuses() -> list[tuple[str, str]]:
    return list(WebhookDelivery.objects.order_by("pk").values_list("status", "last_error"))


@pytest.fixture
def ws(db: None) -> Workspace:
    return Workspace()


@pytest.mark.integration
@pytest.mark.django_db
class TestNoDispatch:
    def test_assigning_an_agent_on_an_archived_board_is_refused(self, ws: Workspace) -> None:
        # K157.4: the write itself is refused, so nothing is left to dispatch.
        _archive(ws.task.column.board_id)

        with pytest.raises(BoardArchived):
            ws.assign(ws.worker.id)

        assert WebhookDelivery.objects.count() == 0
        assert not TaskAssignee.objects.filter(task=ws.task, agent=ws.worker).exists()
        assert Agent.objects.get(pk=ws.worker.pk).archived_at is None

    @pytest.mark.parametrize("routed", [False, True], ids=["direct", "workspace webhook"])
    def test_a_wake_up_on_an_archived_board_dispatches_nothing(
        self, ws: Workspace, routed: bool
    ) -> None:
        # The guard behind the refusal: a wake-up that still reaches an
        # archived board's task (a write that raced the archiving) sends
        # nothing, on either route.
        ws.turn(routed)
        ws.assign(ws.worker.id)
        [entry] = list_activity.execute(ws.id, ws.task.id)
        WebhookDelivery.objects.all().delete()
        _archive(ws.task.column.board_id)

        trigger_agents.execute(
            ws.person, DispatchEvent.TASK_ASSIGNED, ws.task.id, [ws.worker.id], activity=entry
        )

        assert WebhookDelivery.objects.count() == 0

    def test_an_active_board_still_dispatches(self, ws: Workspace) -> None:
        ws.assign(ws.worker.id)

        assert ws.routed() == [("task.assigned", None, ws.worker.id)]


def _pending_dispatch(capture: DjangoCaptureOnCommitCallbacks) -> tuple[WebhookDelivery, "Task"]:
    """A pending dispatch to an agent working on a task, and that task."""
    task = TaskFactory.create()
    agent = agent_with_webhook(task)
    TaskAssignee.objects.create(task=task, agent=agent, agent_status="working")
    with capture(execute=True), transaction.atomic():
        dispatch_id = dispatch_to_agent.execute(agent.id, DispatchEvent.TASK_ASSIGNED, task.id)
    return WebhookDelivery.objects.get(dispatch_id=dispatch_id), task


@pytest.mark.integration
@pytest.mark.django_db
class TestClosePending:
    def test_closes_the_boards_pending_deliveries_as_failed(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        mine, task = _pending_dispatch(django_capture_on_commit_callbacks)
        other, _ = _pending_dispatch(django_capture_on_commit_callbacks)

        assert close_board_deliveries.execute(task.column.board_id) == 1

        mine.refresh_from_db()
        other.refresh_from_db()
        assert (mine.status, mine.last_error) == ("failed", BOARD_ARCHIVED)
        assert (other.status, other.last_error) == ("pending", "")

    def test_leaves_finished_deliveries_alone(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        delivery, task = _pending_dispatch(django_capture_on_commit_callbacks)
        WebhookDelivery.objects.filter(pk=delivery.pk).update(status="delivered")

        assert close_board_deliveries.execute(task.column.board_id) == 0
        assert _statuses() == [("delivered", "")]

    def test_idempotent_closing_twice_is_the_state_of_closing_once(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        _, task = _pending_dispatch(django_capture_on_commit_callbacks)
        close_board_deliveries.execute(task.column.board_id)
        once = _statuses()

        assert close_board_deliveries.execute(task.column.board_id) == 0
        assert _statuses() == once == [("failed", BOARD_ARCHIVED)]

    def test_archiving_the_board_closes_them(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        # K157.5: update_board(archived=True) is the archive that closes them.
        _, task = _pending_dispatch(django_capture_on_commit_callbacks)
        board = task.column.board
        BoardFactory.create(workspace=board.workspace)

        update_board.execute(board.workspace_id, board.pk, archived=True, actor=a_person())

        assert _statuses() == [("failed", BOARD_ARCHIVED)]


@pytest.mark.integration
@pytest.mark.django_db
class TestWorkerOnArchivedBoard:
    def test_replay_a_pending_delivery_of_an_archived_board_closes_without_sending(
        self,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        fake_webhook: Callable[..., FakeWebhook],
    ) -> None:
        webhook = fake_webhook(HttpResponse(200))
        delivery, task = _pending_dispatch(django_capture_on_commit_callbacks)
        _archive(task.column.board_id)

        deliver_dispatch.execute(delivery.dispatch_id)
        deliver_dispatch.execute(delivery.dispatch_id)

        assert webhook.calls == []
        assert _statuses() == [("failed", BOARD_ARCHIVED)]
        # Not the agent's fault: its status on the task is left alone.
        assert TaskAssignee.objects.get(task=task).agent_status == "working"

    def test_an_active_board_still_sends(
        self,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        fake_webhook: Callable[..., FakeWebhook],
    ) -> None:
        webhook = fake_webhook(HttpResponse(200))
        delivery, _ = _pending_dispatch(django_capture_on_commit_callbacks)

        deliver_dispatch.execute(delivery.dispatch_id)

        assert len(webhook.calls) == 1
        assert _statuses() == [("delivered", "")]

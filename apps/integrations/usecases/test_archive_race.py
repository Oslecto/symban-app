"""K157.5 (open point from K157.3): an integration's delivery applied
while its board is being archived never leaves a task on the archived
board. The archive runs in its own thread and keeps its transaction open
until released; the delivery, in another thread, waits for it and then
sees the board archived."""

import threading
import time
from collections.abc import Callable

import pytest
from django.db import connections, transaction

from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.usecases import update_board
from apps.integrations._delivery_helpers import on_integration
from apps.integrations.factories import IntegrationDeliveryFactory
from apps.integrations.models import IntegrationDelivery
from apps.integrations.usecases import apply_delivery
from apps.tasks.models import Task
from apps.workspaces.factories import a_person


def _in_thread(
    work: Callable[[], object], hold: threading.Event | None = None
) -> tuple[threading.Thread, dict[str, object]]:
    result: dict[str, object] = {}

    def run() -> None:
        try:
            with transaction.atomic():
                work()
                result["done"] = True
                if hold is not None:
                    hold.wait(timeout=10)
        finally:
            connections.close_all()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


# transaction=True: each thread commits on its own connection.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestArchiveDuringADelivery:
    def test_a_delivery_during_an_archive_waits_and_applies_nothing(self) -> None:
        integration = on_integration(column=ColumnFactory.create(name="Inbox"))
        board = integration.board
        BoardFactory.create(workspace=board.workspace)
        delivery = IntegrationDeliveryFactory.create(
            integration=integration,
            extracted={"title": "Disk full", "description": "", "group": ""},
        )
        person = a_person()
        release = threading.Event()

        archive, archived = _in_thread(
            lambda: update_board.execute(board.workspace_id, board.pk, archived=True, actor=person),
            hold=release,
        )
        _wait_for(lambda: "done" in archived)
        apply, _ = _in_thread(lambda: apply_delivery.execute(delivery.pk))
        apply.join(timeout=0.5)
        waited = apply.is_alive()
        release.set()
        archive.join(timeout=10)
        apply.join(timeout=10)

        assert waited, "the delivery should wait for the archive to commit"
        row = IntegrationDelivery.objects.get(pk=delivery.pk)
        assert (row.status, row.task_id) == ("failed", None)
        assert row.reason == "The board was archived before this delivery was applied."
        assert not Task.objects.filter(column__board=board).exists()

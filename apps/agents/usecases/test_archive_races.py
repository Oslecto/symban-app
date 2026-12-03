"""K109 review: an archive and an assign_task / request_approval committed
at the same time never leave an archived agent on an open task or holding
an open request. Each runs in its own thread, so its own connection and
transaction; the archive keeps its transaction open until released."""

import threading
import time
from collections.abc import Callable

import pytest
from django.db import connections, transaction

from apps.agents._archive_helpers import World
from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentArchived
from apps.agents.usecases import archive_agent
from apps.tasks.factories import TaskFactory
from apps.tasks.models import ApprovalRequest, TaskAssignee
from apps.tasks.usecases import assign_task, request_approval


def _in_thread(
    work: Callable[[], object], hold: threading.Event | None = None
) -> tuple[threading.Thread, dict[str, object]]:
    result: dict[str, object] = {}

    def run() -> None:
        try:
            with transaction.atomic():
                result["value"] = work()
                result["done"] = True
                if hold is not None:
                    hold.wait(timeout=10)
        except AgentArchived as exc:
            result["error"] = exc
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


def _race(world: World, second: Callable[[], object]) -> tuple[bool, dict[str, object]]:
    """Archive the coder and hold that transaction open, start `second`,
    see whether it waits, then let the archive commit."""
    release = threading.Event()
    first, first_result = _in_thread(
        lambda: archive_agent.execute(world.workspace_id, world.coder.pk, actor=world.person),
        hold=release,
    )
    _wait_for(lambda: "done" in first_result)
    other, other_result = _in_thread(second)
    other.join(timeout=0.5)
    waited = other.is_alive()
    release.set()
    first.join(timeout=10)
    other.join(timeout=10)
    return waited, other_result


# transaction=True: each thread commits on its own connection.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestArchiveRaces:
    def test_an_assign_during_an_archive_waits_and_is_refused(self) -> None:
        world = World()
        fresh = TaskFactory.create(column=world.open_task.column)

        waited, result = _race(
            world,
            lambda: assign_task.execute(
                world.workspace_id, fresh.pk, Actor.agent(world.coder.pk), actor=world.person
            ),
        )

        assert waited, "the assign should wait for the archive to commit"
        assert isinstance(result.get("error"), AgentArchived)
        assert not TaskAssignee.objects.filter(task=fresh, agent=world.coder).exists()

    def test_a_request_during_an_archive_waits_and_is_refused(self) -> None:
        world = World()
        fresh = TaskFactory.create(column=world.open_task.column)

        waited, result = _race(
            world,
            lambda: request_approval.execute(
                Actor.agent(world.coder.pk), world.workspace_id, fresh.pk, "Now?", None, "q9"
            ),
        )

        assert waited, "the request should wait for the archive to commit"
        assert isinstance(result.get("error"), AgentArchived)
        assert not ApprovalRequest.objects.filter(agent=world.coder, state="open").exists()

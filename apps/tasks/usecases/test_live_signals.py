"""Every change an open board shows tells the workspace's open boards once,
on commit (K38.5): what the WebSocket passes on. Counted on the in-memory
channel layer of the dev settings, by subscribing a channel to the
workspace's group, as the consumer does."""

import asyncio
import importlib
import inspect
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction
from pytest_django import DjangoCaptureOnCommitCallbacks
from redis.exceptions import ConnectionError as RedisConnectionError

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.card_fields import FieldInput
from apps.boards.domain.entities import BoardData
from apps.boards.domain.live import group_name
from apps.boards.gateways import board_access_gateway
from apps.boards.usecases import (
    add_board_member,
    add_column,
    create_board,
    get_board,
    list_columns,
    remove_board_member,
    remove_column,
    rename_column,
    reorder_columns,
    set_board_fields,
    set_board_visibility,
    set_column_trigger,
    update_board,
)
from apps.tasks._attachment_helpers import PNG
from apps.tasks.domain.attachments import MCP_MAX_BYTES, AttachmentInfo
from apps.tasks.domain.checklists import ChecklistItemChange
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import (
    add_attachment,
    add_comment,
    add_tag,
    answer_approval,
    archive_task,
    archive_tasks,
    assign_task,
    create_tag,
    create_task,
    delete_tag,
    move_task,
    move_tasks,
    release_agent,
    remove_attachment,
    remove_tag,
    request_approval,
    set_agent_status,
    set_checklist_item,
    set_task_dependencies,
    set_task_parent,
    transition_task,
    unarchive_task,
    unassign_task,
    update_tag,
    update_task,
)
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory

ROOT = Path(__file__).resolve().parents[3]


class World:
    """A workspace with a board (three columns), a task with a checklist
    and an assigned agent with an open approval request, and a second task."""

    def __init__(self) -> None:
        self.ws = WorkspaceFactory.create().id
        self.person = Actor.person(MembershipFactory.create(workspace_id=self.ws).user_id)
        # K395.6: who changes a board's access (with its creator).
        self.owner = Actor.person(
            MembershipFactory.create(workspace_id=self.ws, role=Role.OWNER).user_id
        )
        self.board = create_board.execute(self.ws, BoardData(name="Sales")).id
        # After the board: an agent belongs to one, and works on its tasks (K57.3).
        self.agent = Actor.agent(AgentFactory.create(workspace_id=self.ws).id)
        self.columns = [c.id for c in list_columns.execute(self.ws, self.board)]
        self.task = create_task.execute(
            self.ws,
            self.columns[0],
            TaskData(title="Call", description="- [ ] Dial"),
            actor=self.person,
        ).id
        self.other = create_task.execute(
            self.ws, self.columns[0], TaskData(title="Email"), actor=self.person
        ).id
        assign_task.execute(self.ws, self.task, self.agent, actor=self.agent)
        self.request = request_approval.execute(
            self.agent, self.ws, self.task, "Ok?", None, "ask-1"
        ).pk
        self.tag = create_tag.execute(self.ws, self.board, "P0", "red", actor=self.person).id
        add_tag.execute(self.ws, self.task, self.tag, actor=self.person)


Change = Callable[[World], object]

DEADLINE = FieldInput(name="Deadline", type="date")


def _attach(w: World, event_id: str = "f1") -> AttachmentInfo:
    return add_attachment.execute(
        w.ws,
        w.task,
        "a.png",
        PNG,
        limit=MCP_MAX_BYTES,
        actor=w.agent,
        event=agent_event(w.agent.id, event_id),
    )


def _attach_and_remove(w: World) -> object:
    attachment = _attach(w, "f2")
    return remove_attachment.execute(
        w.ws, attachment.id, actor=w.agent, event=agent_event(w.agent.id, "r1")
    )


# One case per write use case of the boards and tasks apps: the change, and
# its replay, which changes nothing (None when a replay is not defined).
def _remove_member(w: World) -> object:
    board_access_gateway.add_member(w.board, w.person.id)
    return remove_board_member.execute(w.ws, w.board, w.person.id, actor=w.owner)


CASES: dict[str, tuple[Change, Change | None]] = {
    "boards.set_board_visibility": (
        lambda w: set_board_visibility.execute(
            w.ws, w.board, BoardVisibility.PRIVATE, actor=w.owner
        ),
        lambda w: set_board_visibility.execute(
            w.ws, w.board, BoardVisibility.PRIVATE, actor=w.owner
        ),
    ),
    "boards.add_board_member": (
        lambda w: add_board_member.execute(w.ws, w.board, w.person.id, actor=w.owner),
        lambda w: add_board_member.execute(w.ws, w.board, w.person.id, actor=w.owner),
    ),
    "boards.remove_board_member": (
        _remove_member,
        lambda w: remove_board_member.execute(w.ws, w.board, w.person.id, actor=w.owner),
    ),
    "boards.update_board": (
        lambda w: update_board.execute(w.ws, w.board, "Deals", actor=w.person),
        lambda w: update_board.execute(w.ws, w.board, "Deals", actor=w.person),
    ),
    "boards.add_column": (
        lambda w: add_column.execute(
            w.ws, w.board, "QA", agent_event(w.agent.id, "c1"), actor=w.agent
        ),
        lambda w: add_column.execute(
            w.ws, w.board, "QA", agent_event(w.agent.id, "c1"), actor=w.agent
        ),
    ),
    "boards.rename_column": (
        lambda w: rename_column.execute(w.ws, w.columns[0], "Inbox", actor=w.person),
        lambda w: rename_column.execute(w.ws, w.columns[0], "Inbox", actor=w.person),
    ),
    "boards.reorder_columns": (
        lambda w: reorder_columns.execute(w.ws, w.board, w.columns[::-1], actor=w.person),
        lambda w: reorder_columns.execute(w.ws, w.board, w.columns[::-1], actor=w.person),
    ),
    "boards.remove_column": (
        lambda w: remove_column.execute(w.ws, w.columns[2], actor=w.person),
        None,
    ),
    "boards.set_column_trigger": (
        lambda w: set_column_trigger.execute(w.ws, w.columns[1], is_trigger=True, actor=w.person),
        lambda w: set_column_trigger.execute(w.ws, w.columns[1], is_trigger=True, actor=w.person),
    ),
    "boards.set_board_fields": (
        lambda w: set_board_fields.execute(w.ws, w.board, [DEADLINE], actor=w.person),
        lambda w: set_board_fields.execute(w.ws, w.board, [DEADLINE], actor=w.person),
    ),
    "tasks.create_task": (
        lambda w: create_task.execute(
            w.ws, w.columns[1], TaskData(title="New"), agent_event(w.agent.id, "t1"), actor=w.agent
        ),
        lambda w: create_task.execute(
            w.ws, w.columns[1], TaskData(title="New"), agent_event(w.agent.id, "t1"), actor=w.agent
        ),
    ),
    "tasks.update_task": (
        lambda w: update_task.execute(w.ws, w.task, TaskEdit(title="Call Acme"), actor=w.person),
        lambda w: update_task.execute(w.ws, w.task, TaskEdit(title="Call Acme"), actor=w.person),
    ),
    "tasks.set_checklist_item": (
        lambda w: set_checklist_item.execute(
            w.ws, w.task, ChecklistItemChange(0, "Dial", checked=True), actor=w.person
        ),
        lambda w: set_checklist_item.execute(
            w.ws, w.task, ChecklistItemChange(0, "Dial", checked=True), actor=w.person
        ),
    ),
    "tasks.set_task_parent": (
        lambda w: set_task_parent.execute(w.ws, w.other, w.task, actor=w.person),
        lambda w: set_task_parent.execute(w.ws, w.other, w.task, actor=w.person),
    ),
    "tasks.set_task_dependencies": (
        lambda w: set_task_dependencies.execute(w.ws, w.other, [w.task], actor=w.person),
        lambda w: set_task_dependencies.execute(w.ws, w.other, [w.task], actor=w.person),
    ),
    "tasks.move_task": (
        lambda w: move_task.execute(w.ws, w.other, w.columns[0], 0, actor=w.person),
        lambda w: move_task.execute(w.ws, w.other, w.columns[0], 0, actor=w.person),
    ),
    "tasks.transition_task": (
        lambda w: transition_task.execute(
            w.ws,
            w.task,
            w.columns[1],
            "Passing it on",
            actor=w.agent,
            event=agent_event(w.agent.id, "tt1"),
            status=AgentStatus.STOPPED,
        ),
        lambda w: transition_task.execute(
            w.ws,
            w.task,
            w.columns[1],
            "Passing it on",
            actor=w.agent,
            event=agent_event(w.agent.id, "tt1"),
            status=AgentStatus.STOPPED,
        ),
    ),
    "tasks.archive_task": (
        lambda w: archive_task.execute(w.ws, w.other, actor=w.person),
        lambda w: archive_task.execute(w.ws, w.other, actor=w.person),
    ),
    "tasks.archive_tasks": (
        lambda w: archive_tasks.execute(
            w.ws, [w.other], None, actor=w.agent, event=agent_event(w.agent.id, "b1")
        ),
        lambda w: archive_tasks.execute(
            w.ws, [w.other], None, actor=w.agent, event=agent_event(w.agent.id, "b1")
        ),
    ),
    "tasks.move_tasks": (
        lambda w: move_tasks.execute(
            w.ws,
            [w.other],
            w.columns[1],
            0,
            None,
            actor=w.agent,
            event=agent_event(w.agent.id, "b1"),
        ),
        lambda w: move_tasks.execute(
            w.ws,
            [w.other],
            w.columns[1],
            0,
            None,
            actor=w.agent,
            event=agent_event(w.agent.id, "b1"),
        ),
    ),
    "tasks.unarchive_task": (
        lambda w: (
            archive_task.execute(w.ws, w.other, actor=w.person),
            unarchive_task.execute(w.ws, w.other, actor=w.person),
        ),
        lambda w: unarchive_task.execute(w.ws, w.other, actor=w.person),
    ),
    "tasks.assign_task": (
        lambda w: assign_task.execute(w.ws, w.other, w.person, actor=w.person),
        lambda w: assign_task.execute(w.ws, w.other, w.person, actor=w.person),
    ),
    # K109: what archiving an agent does to its tasks (here an unassignment
    # and a withdrawn request on one task); a second call finds nothing.
    "tasks.release_agent": (
        lambda w: release_agent.execute(w.agent.id, actor=w.person),
        lambda w: release_agent.execute(w.agent.id, actor=w.person),
    ),
    "tasks.unassign_task": (
        lambda w: unassign_task.execute(w.ws, w.task, w.agent, actor=w.person),
        lambda w: unassign_task.execute(w.ws, w.task, w.agent, actor=w.person),
    ),
    "tasks.add_comment": (
        lambda w: add_comment.execute(
            w.ws, w.task, "Hi", actor=w.agent, event=agent_event(w.agent.id, "m1")
        ),
        lambda w: add_comment.execute(
            w.ws, w.task, "Hi", actor=w.agent, event=agent_event(w.agent.id, "m1")
        ),
    ),
    "tasks.add_attachment": (lambda w: _attach(w), lambda w: _attach(w)),
    "tasks.remove_attachment": (_attach_and_remove, _attach_and_remove),
    "tasks.request_approval": (
        lambda w: request_approval.execute(w.agent, w.ws, w.other, "Go?", None, "ask-2"),
        lambda w: request_approval.execute(w.agent, w.ws, w.other, "Go?", None, "ask-2"),
    ),
    "tasks.answer_approval": (
        lambda w: answer_approval.execute(w.person, w.ws, w.request, True, None),
        lambda w: answer_approval.execute(w.person, w.ws, w.request, True, None),
    ),
    "tasks.set_agent_status": (
        lambda w: set_agent_status.execute(w.agent, w.task, AgentStatus.WORKING),
        lambda w: set_agent_status.execute(w.agent, w.task, AgentStatus.WORKING),
    ),
    "tasks.create_tag": (
        lambda w: create_tag.execute(
            w.ws, w.board, "P1", "amber", actor=w.person, event=agent_event(w.agent.id, "tag-c")
        ),
        lambda w: create_tag.execute(
            w.ws, w.board, "P1", "amber", actor=w.person, event=agent_event(w.agent.id, "tag-c")
        ),
    ),
    "tasks.update_tag": (
        lambda w: update_tag.execute(
            w.ws, w.tag, "P0 high", None, actor=w.person, event=agent_event(w.agent.id, "tag-u")
        ),
        lambda w: update_tag.execute(
            w.ws, w.tag, "P0 high", None, actor=w.person, event=agent_event(w.agent.id, "tag-u")
        ),
    ),
    "tasks.delete_tag": (
        lambda w: delete_tag.execute(
            w.ws, w.tag, actor=w.person, event=agent_event(w.agent.id, "tag-d")
        ),
        lambda w: delete_tag.execute(
            w.ws, w.tag, actor=w.person, event=agent_event(w.agent.id, "tag-d")
        ),
    ),
    "tasks.add_tag": (
        lambda w: add_tag.execute(w.ws, w.other, w.tag, actor=w.person),
        lambda w: add_tag.execute(w.ws, w.other, w.tag, actor=w.person),
    ),
    "tasks.remove_tag": (
        lambda w: remove_tag.execute(w.ws, w.task, w.tag, actor=w.person),
        lambda w: remove_tag.execute(w.ws, w.task, w.tag, actor=w.person),
    ),
}

# Write use cases no open board shows: a new board appears in the board
# switcher, which the poll does not redraw; an upload link (K434) is a row
# nobody sees, and the file sent to it signals through add_attachment.
NOT_ON_A_BOARD = {"boards.create_board", "tasks.create_upload_link"}


@pytest.fixture
def signals(db: None) -> Iterator[Callable[[World], int]]:
    """How many `board.changed` a world's workspace group got so far."""
    layer = get_channel_layer()
    async_to_sync(layer.flush)()
    channels: dict[int, str] = {}

    def count(world: World) -> int:
        if world.ws not in channels:
            channels[world.ws] = async_to_sync(layer.new_channel)()
            async_to_sync(layer.group_add)(group_name(world.ws), channels[world.ws])
            return 0
        received = 0
        while True:
            try:
                message = async_to_sync(_receive)(layer, channels[world.ws])
            except TimeoutError:
                return received
            assert message == {"type": "board.changed"}
            received += 1

    yield count
    async_to_sync(layer.flush)()


async def _receive(layer: Any, channel: str) -> dict[str, str]:  # Any: channels is untyped
    return await asyncio.wait_for(layer.receive(channel), 0.05)


def _write_use_cases() -> set[str]:
    """Every public use case of boards and tasks whose `execute` takes an
    actor: the writes."""
    found = set()
    for app in ("boards", "tasks"):
        for path in (ROOT / "apps" / app / "usecases").glob("*.py"):
            if path.name.startswith(("_", "test_")):
                continue
            execute = importlib.import_module(f"apps.{app}.usecases.{path.stem}").execute
            if "actor" in inspect.signature(execute).parameters:
                found.add(f"{app}.{path.stem}")
    return found


@pytest.mark.integration
class TestLiveSignals:
    def test_every_write_use_case_is_covered_here(self) -> None:
        writes, covered = _write_use_cases(), set(CASES) | NOT_ON_A_BOARD

        assert writes == covered, (
            "Register every write use case in CASES of apps/tasks/usecases/"
            "test_live_signals.py (or in NOT_ON_A_BOARD if no open board shows it). "
            f"Missing: {sorted(writes - covered)}. No longer a write: {sorted(covered - writes)}."
        )

    @pytest.mark.parametrize("change", [c for c, _ in CASES.values()], ids=list(CASES))
    def test_a_committed_change_signals_once(
        self,
        signals: Callable[[World], int],
        change: Change,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        world = World()
        signals(world)

        with django_capture_on_commit_callbacks(execute=True):
            change(world)

        # These cases make the change they need first: two committed changes.
        twice = (CASES["tasks.unarchive_task"][0], CASES["tasks.remove_attachment"][0])
        expected = 2 if change in twice else 1
        # K174: transition_task composes the use cases of the separate calls,
        # so it signals as they do: the comment, the move and the status.
        if change is CASES["tasks.transition_task"][0]:
            expected = 3
        assert signals(world) == expected

    @pytest.mark.parametrize(
        ("change", "replay"),
        [(c, r) for c, r in CASES.values() if r is not None],
        ids=[name for name, (_, r) in CASES.items() if r is not None],
    )
    def test_replay_signals_nothing(
        self,
        signals: Callable[[World], int],
        change: Change,
        replay: Change,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        world = World()
        change(world)
        signals(world)

        with django_capture_on_commit_callbacks(execute=True):
            replay(world)

        assert signals(world) == 0

    def test_archive_and_unarchive_signal_once_each(
        self,
        signals: Callable[[World], int],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        # K157.5: the switcher of every open board leaves or gets the board.
        world = World()
        create_board.execute(world.ws, BoardData(name="Still active"))
        signals(world)
        counts = []

        for archived in (True, False):
            with django_capture_on_commit_callbacks(execute=True):
                update_board.execute(world.ws, world.board, archived=archived, actor=world.person)
            counts.append(signals(world))

        assert counts == [1, 1]

    def test_a_rolled_back_change_signals_nothing(
        self,
        signals: Callable[[World], int],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        world = World()
        signals(world)

        with (
            django_capture_on_commit_callbacks(execute=True),
            pytest.raises(RuntimeError),
            transaction.atomic(),
        ):
            update_board.execute(world.ws, world.board, "Gone", actor=world.person)
            raise RuntimeError

        assert signals(world) == 0

    def test_another_workspace_hears_nothing(
        self,
        signals: Callable[[World], int],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        mine, theirs = World(), World()
        signals(mine)

        with django_capture_on_commit_callbacks(execute=True):
            update_board.execute(theirs.ws, theirs.board, "Theirs", actor=theirs.person)

        assert signals(mine) == 0

    def test_a_failing_signal_never_fails_the_committed_change(
        self,
        signals: Callable[[World], int],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # Redis down after the commit: the change stays, the error is logged.
        world = World()

        async def redis_down(group: str, message: dict[str, str]) -> None:
            raise RedisConnectionError("Error 61 connecting to redis:6379. Connection refused.")

        monkeypatch.setattr(get_channel_layer(), "group_send", redis_down)

        with django_capture_on_commit_callbacks(execute=True):
            update_board.execute(world.ws, world.board, "Kept", actor=world.person)

        assert get_board.execute(world.ws, world.board).name == "Kept"
        assert "Connection refused" in caplog.text

    def test_a_redis_that_never_answers_holds_a_write_one_second_at_most(
        self,
        signals: Callable[[World], int],
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        # A Redis that accepts the connection and then hangs: the request
        # (and its slot in the concurrency limit) must not wait for it.
        world = World()

        async def hangs(group: str, message: dict[str, str]) -> None:
            await asyncio.sleep(5)

        monkeypatch.setattr(get_channel_layer(), "group_send", hangs)
        started = time.monotonic()

        with django_capture_on_commit_callbacks(execute=True):
            update_board.execute(world.ws, world.board, "Saved", actor=world.person)

        assert time.monotonic() - started < 2
        assert get_board.execute(world.ws, world.board).name == "Saved"
        assert caplog.text.count("Live update not sent") == 1
        assert "Traceback" not in caplog.text

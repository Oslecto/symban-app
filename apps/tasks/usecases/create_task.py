from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.analytics.domain.card_writes import CardAction
from apps.analytics.usecases import record_card_written
from apps.boards.domain.column_names import ColumnChoice, ColumnName, match_column
from apps.boards.domain.exceptions import (
    BoardIdWithoutColumnName,
    ColumnNameNeedsBoard,
    ColumnNotFound,
)
from apps.boards.gateways import board_gateway, column_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, Payload, named
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import ParentNotFound
from apps.tasks.domain.keys import board_task_key, subtask_key
from apps.tasks.domain.mentions import mentions_json
from apps.tasks.domain.subtasks import LinkEnd, check_parent
from apps.tasks.domain.validators import normalize_task_description, normalize_task_title
from apps.tasks.gateways import activity_gateway, task_gateway
from apps.tasks.usecases import _card_field_values, add_tag, assign_task
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._mentions import check_new, wake_mentioned, written_mentions
from apps.tasks.usecases._subtasks import link_end
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from apps.agents.domain.events import AgentEvent
    from apps.boards.models import Column
    from apps.tasks.models import Task


@user_action("create_task")
def execute(
    workspace_id: int,
    target: int | ColumnName | None,
    data: TaskData,
    event: "AgentEvent | None" = None,
    *,
    actor: Actor,
    parent_id: int | None = None,
    board_id: int | None = None,
    assignee: Actor | None = None,
    tag_ids: "Iterable[int]" = (),
    fields: "Mapping[str, object] | None" = None,
) -> "Task":
    """Create a task at the end of a column of the workspace.

    The column row lock serializes concurrent creates in that column, so two
    tasks never get the same position.

    With `parent_id` the task is born a subtask of that task (K54), in
    `target` or, when that is None, in the parent's column; the
    "created" entry names the parent.

    `target` is a column id, or the column's name an agent gave (K71), looked up
    on `board_id` or, without it, on the parent's board; `board_id` is only
    for that. A replay answers before the name is looked up again.

    `event` is set by the MCP tool (#14): the (agent, event_id) is recorded
    before the task, in the same transaction, and a replay answers with the
    task the first call created (CLAUDE.md, "Idempotency"). A call that
    fails rolls the record back, so the agent can retry with the same id.
    The UI passes no event. `actor` (the person, or the agent of the
    event) is who the "created" timeline entry names (#9). The new task is
    published as `task.created` to the workspace webhook (K31.5.2).

    Raises InvalidTaskTitle, ColumnNotFound when the column is not on a
    board of the workspace (or neither a column nor a parent is given),
    ParentNotFound, or the InvalidTaskParent the link breaks; for a name,
    ColumnNameNeedsBoard, BoardNotFound, ColumnNameNotFound or
    ColumnNameAmbiguous; BoardIdWithoutColumnName for a board without one.

    `assignee` and `tag_ids` (K178, agents only: the UI passes neither) run
    assign_task and add_tag on the new task with the same actor, in the
    same transaction: a bad one raises its error (AssigneeNotInWorkspace,
    AgentArchived, AssigneeOnAnotherBoard, TagNotOnBoard, TaskTagLimit) and
    no task is created.

    `fields` (K257.2) are the new task's card field values by key, written
    after its "created" entry with one "edited" entry each, as update_task
    writes them; a bad one raises InvalidFieldValue and no task is
    created.

    Every mention in the description (K115) must name a member of the
    workspace or an active agent of the task's board (InvalidMention); the
    "created" entry keeps them as `mentions_added`, and each mentioned agent
    is woken with `task.mentioned` (K115.4). An integration's task has none
    (K115.2).
    """
    title = normalize_task_title(data.title)
    description = normalize_task_description(data.description)
    mentions = written_mentions(actor, "", description)
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "create_task"):
            return task_gateway.get_task(event_gateway.get_result(event)["task_id"])
        column_id = _column_id(workspace_id, target, actor, parent_id, board_id)
        column = None if column_id is None else column_gateway.lock_column(workspace_id, column_id)
        if column is None:
            raise ColumnNotFound()
        check_acting_board.execute(actor, column.board_id)
        check_new(workspace_id, column.board_id, mentions)
        parent = None if parent_id is None else _locked_parent(workspace_id, parent_id, column)
        position = task_gateway.next_position(column.id)
        task = task_gateway.create_task(
            column.id,
            title,
            description,
            position,
            parent_id,
            board_id=column.board_id,
            key=_new_key(column.board_id, parent),
        )
        payload: Payload = {"column": named(column.id, column.name)}
        if parent is not None:
            payload["parent"] = named(parent.pk, parent.title)
        if mentions:
            payload["mentions_added"] = mentions_json(mentions)
        created = activity_gateway.record(task.id, ActivityKind.CREATED, actor, payload=payload)
        record_card_written.execute(
            workspace_id, column.board_id, task.id, CardAction.CREATE, actor
        )
        entry = activity_entry(created)
        publish_task_event.execute(actor, DispatchEvent.TASK_CREATED, task.id, activity=entry)
        wake_mentioned(actor, workspace_id, task.id, mentions, entry)
        task_changed(task.id)
        if fields:
            _card_field_values.apply(column.board_id, task.id, fields, actor)
        _assign_and_tag(workspace_id, task.id, assignee, tag_ids, actor)
        if event is not None:
            event_gateway.save_result(event, {"task_id": task.id})
        return task


def _assign_and_tag(
    workspace_id: int,
    task_id: int,
    assignee: Actor | None,
    tag_ids: "Iterable[int]",
    actor: Actor,
) -> None:
    if assignee is not None:
        assign_task.execute(workspace_id, task_id, assignee, actor=actor)
    # A repeated id counts once: add_tag would no-op it, this spares the query.
    for tag_id in dict.fromkeys(tag_ids):
        add_tag.execute(workspace_id, task_id, tag_id, actor=actor)


def _column_id(
    workspace_id: int,
    column: int | ColumnName | None,
    actor: Actor,
    parent_id: int | None,
    board_id: int | None,
) -> int | None:
    """The id of the column the task goes to, None when nothing names one."""
    if not isinstance(column, ColumnName):
        if board_id is not None:
            raise BoardIdWithoutColumnName()
        if column is None and parent_id is not None:
            return _parent_column_id(workspace_id, parent_id)
        return column
    if board_id is None:
        if parent_id is None:
            raise ColumnNameNeedsBoard()
        board_id = task_gateway.find_board_id(workspace_id, parent_id)
        if board_id is None:
            raise ParentNotFound()
    board = board_gateway.get_board(workspace_id, board_id)
    # Before the lookup: the error lists the columns of a board this agent
    # may not write on (K57.4).
    check_acting_board.execute(actor, board.id)
    columns = column_gateway.list_columns(board.id)
    return match_column(
        column, board.name, [ColumnChoice(c.id, c.name, c.position) for c in columns]
    )


def _new_key(board_id: int, parent: "Task | None") -> str:
    """The key the new task is born with (K68): the board's next number, or
    for a subtask its parent's next one, which spends none of the board's.
    Both counters are taken with an UPDATE that holds the row until the
    transaction ends, so concurrent creates never read the same number."""
    if parent is not None:
        return subtask_key(parent.key, task_gateway.take_child_number(parent.pk))
    prefix, number = board_gateway.take_task_number(board_id)
    return board_task_key(prefix, number)


def _parent_column_id(workspace_id: int, parent_id: int) -> int:
    """Where a subtask created without a column goes: its parent's column."""
    parent = task_gateway.find_task(workspace_id, parent_id)
    if parent is None:
        raise ParentNotFound()
    return parent.column_id


def _locked_parent(workspace_id: int, parent_id: int, column: "Column") -> "Task":
    """The parent, row-locked (after the column, the order the moves use)
    and checked against the new task's board, so a concurrent link cannot
    make it a subtask meanwhile."""
    parent = task_gateway.lock_tasks(workspace_id, {parent_id}).get(parent_id)
    if parent is None:
        raise ParentNotFound()
    new_task = LinkEnd(
        id=None, board_id=column.board_id, parent_id=None, has_subtasks=False, archived=False
    )
    check_parent(new_task, link_end(parent))
    return parent

from typing import TYPE_CHECKING

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.usecases import check_acting_board
from apps.analytics.domain.card_writes import CardAction
from apps.analytics.usecases import record_card_written
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, Payload
from apps.tasks.domain.edits import TaskEdit, task_changes
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.mentions import MentionRef, mentions_json, new_mentions
from apps.tasks.gateways import activity_gateway, task_gateway
from apps.tasks.usecases import _card_field_values
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._mentions import check_new, wake_mentioned
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.tasks.models import Task


def _edited(changes: dict[str, str], mentions: tuple[MentionRef, ...]) -> Payload:
    # The new title reads well in the timeline; a description may be long,
    # so only its name is kept, with the mentions it added (K115).
    payload: Payload = {"fields": list(changes)}
    if "title" in changes:
        payload["title"] = changes["title"]
    if mentions:
        payload["mentions_added"] = mentions_json(mentions)
    return payload


@user_action("update_task")
def execute(workspace_id: int, task_id: int, edit: TaskEdit, *, actor: Actor) -> "Task":
    """Edit the title, description and/or card field values of a task of the caller's
    workspace, as `actor`. A field the edit leaves as None keeps its value.

    Mirror state (CLAUDE.md, "Idempotency"): the edit names the final title
    and description, so a replay ends in the same state and, comparing with
    the locked row, writes nothing: neither the task nor an "edited"
    timeline entry (#9), nor a `task.edited` event (K31.5.2).

    Shared by the task modal's inline edit and the MCP `update_task` tool
    (#15).

    Only the mentions the new description adds (K115) are checked and
    recorded as `mentions_added`, and only their agents are woken with
    `task.mentioned` (K115.4): an old mention of an agent archived since
    never blocks a save, and a replay adds and wakes none.

    `edit.fields` (K257.2) sets card field values by key, in the same
    transaction: each value that changes gets its own "edited" entry and
    `task.edited` event; a value already so writes nothing (mirror state).
    Shared with the card's Fields section (K257.3).

    Raises TaskNotFound (also for a task of another workspace),
    InvalidTaskTitle, InvalidMention or InvalidFieldValue; nothing is
    written then.
    """
    with transaction.atomic():
        task = task_gateway.lock_task(workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        board_id = task.column.board_id
        check_acting_board.execute(actor, board_id)
        changes = task_changes(task.title, task.description, edit)
        if changes:
            _edit_text(workspace_id, board_id, task, changes, actor)
        fields_changed = edit.fields is not None and _card_field_values.apply(
            board_id, task_id, edit.fields, actor
        )
        if changes or fields_changed:
            record_card_written.execute(workspace_id, board_id, task_id, CardAction.UPDATE, actor)
            task_changed(task_id)
        return task_gateway.get_task(task_id)


def _edit_text(
    workspace_id: int, board_id: int, task: "Task", changes: dict[str, str], actor: Actor
) -> None:
    """Write the new title and/or description, with their one "edited"
    entry, its event and the agents the description newly mentions."""
    mentions = new_mentions(task.description, changes.get("description", ""))
    check_new(workspace_id, board_id, mentions)
    task_gateway.update_fields(task.pk, changes)
    edited = activity_gateway.record(
        task.pk, ActivityKind.EDITED, actor, payload=_edited(changes, mentions)
    )
    entry = activity_entry(edited)
    publish_task_event.execute(actor, DispatchEvent.TASK_EDITED, task.pk, activity=entry)
    wake_mentioned(actor, workspace_id, task.pk, mentions, entry)

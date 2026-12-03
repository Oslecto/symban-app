from apps.boards.domain.exceptions import BoardError
from apps.boards.domain.links import card_path
from apps.boards.usecases import get_board
from apps.dispatches.domain.summaries import AgentDelivery
from apps.dispatches.usecases import last_task_deliveries
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.attachment_json import attachment_json
from apps.mcp.tools.base import JSONObject, ReadTool, ToolError
from apps.mcp.tools.list_deliveries import delivery_json
from apps.mcp.tools.ports import (
    assignee_json,
    dependency_json,
    domain_errors_as_tool_errors,
    last_activity_json,
    progress_json,
    tag_json,
    to_json,
)
from apps.tasks.domain.attachments import AttachmentInfo
from apps.tasks.domain.cards import WaitingRequest
from apps.tasks.domain.changes import clipped_entry_json
from apps.tasks.domain.details import TaskDetail
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.subtasks import ParentRef, Subtask
from apps.tasks.domain.timeline import ActivityEntry
from apps.tasks.usecases import (
    find_task_by_key,
    get_task,
    list_activity,
    list_attachments,
    list_task_fields,
)
from core.canonical import public_url

# How many of the newest timeline entries get_task embeds; list_activity
# reads up to 200.
RECENT_ACTIVITY = 20

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "key": {
            "type": "string",
            "minLength": 1,
            "description": "The card's key, e.g. K68, with board_id instead of task_id.",
        },
        "board_id": {
            "type": "integer",
            "minimum": 1,
            "description": "The board of key (list_boards).",
        },
    },
    "additionalProperties": False,
}


def _request_json(request: WaitingRequest | None) -> JSONObject | None:
    if request is None:
        return None
    return {
        "id": request.id,
        "question": request.question,
        "action_label": request.action_label,
        "agent": {"id": request.agent_id, "name": request.agent_name},
        "to": to_json(request.to),
    }


def _parent_json(parent: ParentRef | None) -> JSONObject | None:
    if parent is None:
        return None
    column = {"id": parent.column_id, "name": parent.column_name}
    return {"id": parent.id, "key": parent.key, "title": parent.title, "column": column}


def _subtask_json(subtask: Subtask) -> JSONObject:
    return {
        "id": subtask.id,
        "key": subtask.key,
        "title": subtask.title,
        "column": {"id": subtask.column_id, "name": subtask.column_name},
        "archived": subtask.archived,
        "waiting": subtask.waiting,
        "done": subtask.done,
    }


def _agent_delivery_json(item: AgentDelivery) -> JSONObject:
    return {"agent": {"id": item.agent_id, "name": item.agent_name}, **delivery_json(item.delivery)}


def detail_json(
    task: TaskDetail,
    deliveries: list[AgentDelivery],
    activity: list[ActivityEntry],
    attachments: list[AttachmentInfo],
) -> JSONObject:
    # `column_id` stays next to `column` so callers of the earlier shape
    # (`{id, title, description, column_id, position}`) keep working.
    return {
        "id": task.id,
        "key": task.key,
        "title": task.title,
        "description": task.description,
        "board_id": task.board_id,
        "column_id": task.column_id,
        "column": {"id": task.column_id, "name": task.column_name},
        "position": task.position,
        "archived": task.archived,
        "tags": [tag_json(tag) for tag in task.tags],
        "parent": _parent_json(task.parent),
        "subtasks": [_subtask_json(subtask) for subtask in task.subtasks],
        "progress": progress_json(task.progress),
        # K212: what it waits on, the keys that wait on it, and whether any
        # dependency is not done yet.
        "depends_on": [dependency_json(dependency) for dependency in task.depends_on],
        "blocks": list(task.blocks),
        "blocked": task.blocked,
        **last_activity_json(task.last_activity_at, stalled=task.stalled),
        "assignees": [assignee_json(assignee) for assignee in task.assignees],
        "approval_request": _request_json(task.waiting),
        # K85: without their bytes (get_attachment reads them).
        "attachments": [attachment_json(attachment) for attachment in attachments],
        "deliveries": [_agent_delivery_json(item) for item in deliveries],
        "activity": [clipped_entry_json(entry) for entry in activity],
    }


def _task_id(scope: InWorkspace, arguments: JSONObject) -> int:
    """`task_id`, or the id of the task with `key` on `board_id` (K68). The
    schema subset has no oneOf: "exactly one way" is checked here, at the
    edge."""
    task_id, key, board_id = (arguments.get(name) for name in ("task_id", "key", "board_id"))
    if task_id is not None and key is None and board_id is None:
        return int(task_id)
    if task_id is None and key is not None and board_id is not None:
        return find_task_by_key.execute(scope.workspace_id, board_id, key)
    raise ToolError("Give task_id, or key and board_id.")


def _get_task(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    # The same use cases as the task modal, so an agent reads what a person
    # sees (ADR-001), timeline included.
    with domain_errors_as_tool_errors((TaskError, BoardError)):
        task = get_task.execute(scope.workspace_id, _task_id(scope, arguments))
        deliveries = last_task_deliveries.execute(scope.workspace_id, task.id)
        activity = list_activity.execute(scope.workspace_id, task.id, RECENT_ACTIVITY)
        attachments = list_attachments.execute(scope.workspace_id, task.id)
        fields = list_task_fields.for_task(scope.workspace_id, task.id)
        board = get_board.execute(scope.workspace_id, task.board_id)
    # K257.2: the card field values, by key ({} with none). K345: the card's
    # page, to link to it with its key and title.
    url = public_url(card_path(board.pk, board.name, task.id, task.key, task.title))
    detail = detail_json(task, deliveries, activity, attachments)
    return {"task": {**detail, "fields": fields, "url": url}}


TOOL = ReadTool(
    name="get_task",
    description=(
        "One task, by task_id or key with board_id: description, column, assignees, open "
        "request, parent or subtasks, tags, attachments, deliveries, last 20 entries, text "
        "cut to 280 (list_activity has all)."
    ),
    input_schema=INPUT_SCHEMA,
    handler=_get_task,
)

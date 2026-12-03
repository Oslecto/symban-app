from typing import TYPE_CHECKING, Protocol

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.column_names import ColumnName
from apps.boards.domain.exceptions import BoardError
from apps.boards.domain.links import card_path
from apps.boards.usecases import get_board
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, ToolError, WriteTool, with_as_agent
from apps.mcp.tools.field_json import VALUES_PROPERTY, task_fields
from apps.mcp.tools.ports import (
    COLUMN_NAME_PROPERTY,
    DomainErrors,
    TaskRecord,
    column_argument,
    domain_errors_as_tool_errors,
    tag_json,
    task_json,
)
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import create_task as create_task_use_case
from apps.tasks.usecases import get_task
from core.canonical import public_url

if TYPE_CHECKING:
    from apps.tasks.models import Task


class CreateTask(Protocol):
    """Create a task at the end of a column of the workspace, as the agent.

    Idempotent per (agent_id, event_id): the use case records the event in a
    table with a unique constraint, in the same transaction as the task, and
    answers a replay with the task it created the first time (CLAUDE.md,
    "Idempotency"). With `parent_id` the task is born a subtask of it (K54),
    in the parent's column when `column` is None. A column name is looked
    up on `board_id` or the parent's board (K71). Raises domain errors for
    a blank title, a column outside the workspace, a column name that is
    not exactly one column of the board, or a broken subtask rule.
    """

    def __call__(
        self,
        agent_id: int,
        workspace_id: int,
        column: int | ColumnName | None,
        title: str,
        description: str,
        event_id: str,
        parent_id: int | None,
        board_id: int | None,
        *,
        assignee: Actor | None,
        tag_ids: tuple[int, ...],
        fields: JSONObject | None,
    ) -> TaskRecord: ...


class CardUrl(Protocol):
    """The card's page URL, absolute (K345)."""

    def __call__(self, workspace_id: int, task_id: int) -> str: ...


class ReadFields(Protocol):
    """The new task's card field values, for a call that set them (K257.2)."""

    def __call__(self, workspace_id: int, task: TaskRecord) -> JSONObject: ...


class ReadCard(Protocol):
    """The new task's assignees and tags, for a call that set them (K178)."""

    def __call__(self, workspace_id: int, task_id: int) -> JSONObject: ...


INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "column_id": {
            "type": "integer",
            "minimum": 1,
            "description": ("Optional with parent_id (the parent's column). Not with column_name."),
        },
        "column_name": COLUMN_NAME_PROPERTY,
        "board_id": {
            "type": "integer",
            "minimum": 1,
            "description": ("The board of column_name. Default: the parent's board."),
        },
        "parent_id": {
            "type": "integer",
            "minimum": 1,
            "description": ("Create it as a subtask of this task (same board, not a subtask)."),
        },
        "title": {"type": "string", "minLength": 1},
        "description": {"type": "string"},
        "event_id": EVENT_ID_PROPERTY,
        "assignee_agent_id": {
            "type": "integer",
            "minimum": 1,
            "description": "Assign this agent of the task's board (list_agents).",
        },
        "assignee_person_id": {
            "type": "integer",
            "minimum": 1,
            "description": "Assign this person of the workspace (list_people).",
        },
        "tag_ids": {
            "type": "array",
            "items": {"type": "integer", "minimum": 1},
            "description": "Tags of the task's board to attach (list_tags), up to 20.",
        },
        "fields": VALUES_PROPERTY,
    },
    "required": ["title", "event_id"],
    "additionalProperties": False,
}


def _assignee(arguments: JSONObject) -> Actor | None:
    """The optional assignee (K178). The schema subset has no oneOf, so
    "at most one" is checked here, at the edge, like assignee_argument."""
    agent_id, person_id = arguments.get("assignee_agent_id"), arguments.get("assignee_person_id")
    if agent_id is not None and person_id is not None:
        raise ToolError("Give at most one of assignee_agent_id or assignee_person_id.")
    if agent_id is not None:
        return Actor.agent(agent_id)
    return None if person_id is None else Actor.person(person_id)


def _card_url(workspace_id: int, task_id: int) -> str:
    """The new card's page (K345), to link to it with its key and title."""
    task = get_task.execute(workspace_id, task_id)
    board = get_board.execute(workspace_id, task.board_id)
    return public_url(card_path(board.pk, board.name, task.id, task.key, task.title))


def _read_card(workspace_id: int, task_id: int) -> JSONObject:
    detail = get_task.execute(workspace_id, task_id)
    return {
        "assignees": [
            {"kind": a.actor.kind.value, "id": a.actor.id, "name": a.name} for a in detail.assignees
        ],
        "tags": [tag_json(tag) for tag in detail.tags],
    }


def build(
    create_task: CreateTask,
    domain_errors: DomainErrors,
    read_card: ReadCard = _read_card,
    read_fields: ReadFields = task_fields,
    card_url: CardUrl = _card_url,
) -> WriteTool:
    """The tool over any CreateTask: the real use case below, a fake in the
    unit tests."""

    def handler(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
        column, parent_id = column_argument(arguments), arguments.get("parent_id")
        # The schema subset has no anyOf: "at least one" is checked here, at
        # the edge, like assignee_argument's "exactly one".
        if column is None and parent_id is None:
            raise ToolError("Give column_id, parent_id or both.")
        assignee, tag_ids = _assignee(arguments), tuple(arguments.get("tag_ids", ()))
        with domain_errors_as_tool_errors(domain_errors):
            task = create_task(
                agent.id,
                agent.workspace_id,
                column,
                arguments["title"],
                arguments.get("description", ""),
                arguments["event_id"],
                parent_id,
                arguments.get("board_id"),
                assignee=assignee,
                tag_ids=tag_ids,
                fields=arguments.get("fields"),
            )
        # Only a call that uses them gets them back: the answer of any
        # other call stays as it was before K178.
        result = task_json(task) | {"url": card_url(agent.workspace_id, task.id)}
        if assignee is not None or "tag_ids" in arguments:
            result |= read_card(agent.workspace_id, task.id)
        if "fields" in arguments:
            result["fields"] = read_fields(agent.workspace_id, task)
        return {"task": result}

    return WriteTool(
        name="create_task",
        description=(
            "Create a task at the bottom of a column, or a subtask with parent_id (in the "
            "parent's column by default). column_name needs board_id or parent_id. Optional "
            "assignee_*, tag_ids, fields: all or nothing."
        ),
        input_schema=with_as_agent(INPUT_SCHEMA),
        handler=handler,
    )


def _create_task(
    agent_id: int,
    workspace_id: int,
    column: int | ColumnName | None,
    title: str,
    description: str,
    event_id: str,
    parent_id: int | None,
    board_id: int | None,
    *,
    assignee: Actor | None,
    tag_ids: tuple[int, ...],
    fields: JSONObject | None,
) -> "Task":
    return create_task_use_case.execute(
        workspace_id,
        column,
        TaskData(title=title, description=description),
        agent_event(agent_id, event_id),
        actor=Actor.agent(agent_id),
        parent_id=parent_id,
        board_id=board_id,
        assignee=assignee,
        tag_ids=tag_ids,
        fields=fields,
    )


TOOL = build(_create_task, (TaskError, BoardError, AgentError))

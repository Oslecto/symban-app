"""What the task tools need from their use cases.

The task use cases are built in Front A's stack (#8, #14, #15, #16, #21). Each
task tool is written against a small port: a Protocol with the use case's
signature, so its unit tests run on a fake; the module ends with
`TOOL = build(<adapter over the use case>, <domain errors>)`, which the
registry serves. The `Task` model satisfies TaskRecord as it is.
"""

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Protocol

from apps.agents.domain.actors import Actor
from apps.boards.domain.column_names import ColumnName
from apps.mcp.tools.base import JSONObject, ToolError
from apps.tasks.domain.activity import MAX_COMMENT_LENGTH
from apps.tasks.domain.approvals import ApprovalOption, keyed_options
from apps.tasks.domain.batches import MAX_TASK_BATCH, BatchResult
from apps.tasks.domain.cards import CardAssignee
from apps.tasks.domain.dependencies import Dependency
from apps.tasks.domain.statuses import StatusVia
from apps.tasks.domain.subtasks import Progress
from apps.tasks.domain.timeline import ActivityAuthor
from apps.workspaces.domain.entities import Person

DomainErrors = tuple[type[Exception], ...]


class TaskRecord(Protocol):
    @property
    def id(self) -> int: ...

    @property
    def key(self) -> str: ...

    @property
    def title(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def column_id(self) -> int: ...

    @property
    def position(self) -> int | None: ...

    @property
    def archived_at(self) -> datetime | None: ...

    @property
    def parent_id(self) -> int | None: ...


class ColumnRecord(Protocol):
    """What the board and column tools read of a column; the `Column`
    model satisfies it as it is."""

    @property
    def id(self) -> int: ...

    @property
    def name(self) -> str: ...

    @property
    def position(self) -> int: ...

    @property
    def is_trigger(self) -> bool: ...


def column_json(column: ColumnRecord) -> JSONObject:
    return {
        "id": column.id,
        "name": column.name,
        "position": column.position,
        "is_trigger": column.is_trigger,
    }


def task_json(task: TaskRecord) -> JSONObject:
    return {
        "id": task.id,
        "key": task.key,
        "title": task.title,
        "description": task.description,
        "column_id": task.column_id,
        "position": task.position,
        "archived": task.archived_at is not None,
        # K54: the task it is a subtask of, or None.
        "parent_id": task.parent_id,
    }


class TagRecord(Protocol):
    """A tag on a task. TagData and the Tag model both satisfy it."""

    @property
    def id(self) -> int: ...

    @property
    def name(self) -> str: ...

    @property
    def color(self) -> str: ...


def tag_json(tag: TagRecord) -> JSONObject:
    return {"id": tag.id, "name": tag.name, "color": tag.color}


def task_tags_json(task: object) -> list[JSONObject]:
    """Tags already loaded on the task (prefetch), in board order.
    A stand-in with no tags attribute reads as none."""
    relation = getattr(task, "tags", None)
    if relation is None:
        return []
    if isinstance(relation, (list, tuple)):
        return [tag_json(tag) for tag in relation]
    return [tag_json(tag) for tag in relation.all()]


def compact_task_json(task: TaskRecord) -> JSONObject:
    """A task without its description, for agents that only need where it
    is (K69: list_tasks with `compact`)."""
    return {
        "id": task.id,
        "key": task.key,
        "title": task.title,
        "column_id": task.column_id,
        "position": task.position,
        "archived": task.archived_at is not None,
        "parent_id": task.parent_id,
    }


def progress_json(progress: Progress | None) -> JSONObject | None:
    """A parent's progress (K54); None for a task with no subtasks."""
    if progress is None:
        return None
    return {"done": progress.done, "total": progress.total, "waiting": progress.waiting}


def dependency_json(dependency: Dependency) -> JSONObject:
    """A task another depends on (K212), as get_task and
    set_task_dependencies show it."""
    return {
        "id": dependency.id,
        "key": dependency.key,
        "title": dependency.title,
        "column": {"id": dependency.column_id, "name": dependency.column_name},
        "done": dependency.done,
    }


def blocked_by_json(keys: Sequence[str]) -> JSONObject:
    """K212.3: list_tasks and get_board say what a blocked task waits on,
    and nothing on the others, so they cost nothing."""
    return {"blocked_by": list(keys)} if keys else {}


COLUMN_NAME_PROPERTY: JSONObject = {
    "type": "string",
    "minLength": 1,
    "description": "Column name, whole, any case or accents. Not with column_id.",
}


def column_argument(arguments: JSONObject) -> int | ColumnName | None:
    """The column the arguments name, by id or by name (K71), or None. The
    schema subset has no oneOf, so "not both" is checked here, at the edge."""
    column_id, column_name = arguments.get("column_id"), arguments.get("column_name")
    if column_id is not None and column_name is not None:
        raise ToolError("Give exactly one of column_id or column_name.")
    return ColumnName(column_name) if column_name is not None else column_id


# The arguments naming one assignee, shared by assign_task and unassign_task.
ASSIGNEE_PROPERTIES: JSONObject = {
    "task_id": {"type": "integer", "minimum": 1},
    "agent_id": {
        "type": "integer",
        "minimum": 1,
        "description": "An agent of your workspace (list_agents), you included.",
    },
    "person_id": {
        "type": "integer",
        "minimum": 1,
        "description": "A person of your workspace (list_people).",
    },
}


def assignee_argument(arguments: JSONObject) -> tuple[Actor, JSONObject]:
    """The one assignee the arguments name, and its JSON echo. The schema
    subset has no oneOf, so "exactly one" is checked here, at the edge, like
    the rest of the argument validation."""
    agent_id, person_id = arguments.get("agent_id"), arguments.get("person_id")
    if agent_id is not None and person_id is None:
        return Actor.agent(agent_id), {"agent_id": agent_id}
    if person_id is not None and agent_id is None:
        return Actor.person(person_id), {"person_id": person_id}
    raise ToolError("Give exactly one of agent_id or person_id.")


def via_json(via: StatusVia | None) -> JSONObject | None:
    """Whose connection an agent's status came through (K240): an OAuth
    connection's person or a workspace token's label; None otherwise."""
    return None if via is None else {"kind": via.kind.value, "name": via.name}


def assignee_json(assignee: CardAssignee) -> JSONObject:
    """A person or an agent on a task; `status` is the agent's own (`none`
    for people), `status_since` when it last changed (K70; None for
    people), `via` whose connection set it (K240)."""
    since = assignee.status_since
    return {
        "kind": assignee.actor.kind.value,
        "id": assignee.actor.id,
        "name": assignee.name,
        "status": assignee.status.value,
        "status_since": None if since is None else since.isoformat(),
        # K109: an archived agent left on a done task (always false for people).
        "archived": assignee.archived,
        "via": via_json(assignee.via),
    }


def last_activity_json(last_activity_at: datetime | None, *, stalled: bool) -> JSONObject:
    """A task's last activity and whether its working agent looks stuck (K70)."""
    return {
        "last_activity_at": None if last_activity_at is None else last_activity_at.isoformat(),
        "stalled": stalled,
    }


class KeyedTask(Protocol):
    """What the approval tools read of a request's task: its key (K203.2)."""

    @property
    def key(self) -> str: ...


class ApprovalRecord(Protocol):
    """What the approval tools read of a request; the `ApprovalRequest`
    model (#22) satisfies it as it is."""

    @property
    def id(self) -> int: ...

    @property
    def task_id(self) -> int: ...

    @property
    def task(self) -> KeyedTask: ...

    @property
    def agent_id(self) -> int: ...

    @property
    def question(self) -> str: ...

    @property
    def action_label(self) -> str: ...

    @property
    def state(self) -> str: ...

    @property
    def answer(self) -> str: ...

    @property
    def answered_by_person_id(self) -> int | None: ...

    @property
    def answered_by_agent_id(self) -> int | None: ...

    @property
    def options(self) -> Sequence[str]: ...

    @property
    def multiple(self) -> bool: ...

    @property
    def choices(self) -> Sequence[str]: ...


class AnswerApproval(Protocol):
    """Answer an open request as the agent (#23) with text (reply; approve
    has its own port, with choices). A request already answered comes back as it
    is (compare and set), so a retry is safe. Raises domain errors for a
    superseded request, the agent's own request, one outside the workspace
    or a reply without text."""

    def __call__(
        self, agent_id: int, workspace_id: int, request_id: int, text: str | None
    ) -> ApprovalRecord: ...


def _answered_by(request: ApprovalRecord) -> JSONObject | None:
    if request.answered_by_agent_id is not None:
        return {"kind": "agent", "id": request.answered_by_agent_id}
    if request.answered_by_person_id is not None:
        return {"kind": "person", "id": request.answered_by_person_id}
    return None


def answered_by_json(author: ActivityAuthor | None) -> JSONObject | None:
    """Who answered a request, by name (K67); None while it is not answered."""
    if author is None:
        return None
    return {"kind": author.kind, "id": author.id, "name": author.name}


def to_json(person: Person | None) -> JSONObject | None:
    """K413: the one person a request asked, while they can still answer
    it; None when it is for anyone."""
    if person is None:
        return None
    return {"id": person.id, "name": person.display_name}


def options_json(options: Iterable[ApprovalOption]) -> list[JSONObject]:
    """K269: the options of a request as the approval tools send them."""
    return [{"key": option.key, "label": option.label} for option in options]


def approval_json(request: ApprovalRecord) -> JSONObject:
    return {
        "id": request.id,
        "task_id": request.task_id,
        "task_key": request.task.key,
        "agent_id": request.agent_id,
        "question": request.question,
        "action_label": request.action_label,
        "state": request.state,
        "answer": request.answer,
        "answered_by": _answered_by(request),
        "options": options_json(keyed_options(request.options)),
        "multiple": request.multiple,
        "choices": list(request.choices),
    }


@contextmanager
def domain_errors_as_tool_errors(errors: DomainErrors) -> Iterator[None]:
    """Turn the use case's domain exceptions into ToolError, as a view turns
    them into a flash message. Anything else propagates."""
    try:
        yield
    except errors as exc:
        raise ToolError(str(exc)) from exc


# K177: the arguments archive_tasks and move_tasks share.
TASK_IDS_PROPERTY: JSONObject = {
    "type": "array",
    "items": {"type": "integer", "minimum": 1},
    "minItems": 1,
    "maxItems": MAX_TASK_BATCH,
    "description": "Distinct tasks of your board; all or nothing.",
}
BATCH_COMMENT_PROPERTY: JSONObject = {
    "type": "string",
    "minLength": 1,
    "description": f"Posted on each task before the change; up to {MAX_COMMENT_LENGTH} characters.",
}


def batch_task_json(task: TaskRecord, result: BatchResult) -> JSONObject:
    """A task of a batch's answer (K177): compact, as 50 descriptions would
    swamp it, plus the comment the batch posted on it, if any."""
    comment_id = result.comment_id(task.id)
    extra = {} if comment_id is None else {"comment_id": comment_id}
    return {**compact_task_json(task), **extra}

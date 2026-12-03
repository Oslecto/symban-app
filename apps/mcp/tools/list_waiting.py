from collections.abc import Callable, Collection
from typing import Protocol

from apps.agents.domain.credentials import AuthContext
from apps.agents.usecases import check_reach
from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import McpSession
from apps.mcp.tools.base import JSONObject, SessionTool, ToolError
from apps.mcp.tools.ports import (
    DomainErrors,
    answered_by_json,
    domain_errors_as_tool_errors,
    options_json,
    to_json,
)
from apps.tasks.domain.answered import (
    DEFAULT_ANSWERED_LIMIT,
    MAX_ANSWERED_LIMIT,
    AnsweredPage,
    AnsweredTask,
)
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.waiting import WaitingOnYou, WaitingTask
from apps.tasks.usecases import list_answered as list_answered_use_case
from apps.tasks.usecases import list_waiting as list_waiting_use_case


class ListWaiting(Protocol):
    """The tasks of the workspace with an open approval request, one entry
    per task with its current request (#24). Raises a domain error for a
    board or an agent outside the workspace."""

    def __call__(
        self,
        workspace_id: int,
        board_id: int | None = None,
        agent_id: int | None = None,
        *,
        within: Collection[int] | None,
    ) -> WaitingOnYou: ...


class ListAnswered(Protocol):
    """The answered requests of the workspace, a page after a cursor (K67).
    Raises a domain error for a board or an agent outside the workspace, or
    a bad since or cursor."""

    def __call__(
        self,
        workspace_id: int,
        *,
        board_id: int | None,
        agent_id: int | None,
        since: str | None,
        cursor: str | None,
        limit: int,
        within: Collection[int] | None,
    ) -> AnsweredPage: ...


# Paging over answers; an open request waits until answered, so it has none.
ANSWERED_ONLY = ("since", "cursor", "limit")

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "board_id": {"type": "integer", "minimum": 1, "description": "Only this board's."},
        "state": {
            "type": "string",
            "enum": ["open", "answered"],
            "description": ("open (default): waiting now. answered: answered ones, by time."),
        },
        "agent_id": {
            "type": "integer",
            "minimum": 1,
            "description": "Only the requests this agent asked (list_agents).",
        },
        "since": {
            "type": "string",
            "description": "answered only: ISO 8601; answers given then or later.",
        },
        "cursor": {
            "type": "string",
            "description": "answered only: the cursor of your previous call. Not with since.",
        },
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": MAX_ANSWERED_LIMIT,
            "description": f"answered only: {DEFAULT_ANSWERED_LIMIT} when left out.",
        },
    },
    "additionalProperties": False,
}


def _task_json(entry: WaitingTask | AnsweredTask) -> JSONObject:
    return {
        "id": entry.task_id,
        "key": entry.task_key,
        "title": entry.task_title,
        "board_id": entry.board_id,
        "board_name": entry.board_name,
    }


def _open_json(entry: WaitingTask) -> JSONObject:
    request = entry.request
    return {
        "task": _task_json(entry),
        "approval_request": {
            "id": request.id,
            "question": request.question,
            "action_label": request.action_label,
            "agent": {"id": request.agent_id, "name": request.agent_name},
            "created_at": entry.asked_at.isoformat(),
            "answered_at": None,
            "options": options_json(request.options),
            "multiple": request.multiple,
            "to": to_json(request.to),
        },
    }


def _answered_json(entry: AnsweredTask) -> JSONObject:
    request = entry.request
    return {
        "task": _task_json(entry),
        "approval_request": {
            "id": request.id,
            "question": request.question,
            "action_label": request.action_label,
            "agent": {"id": request.agent_id, "name": request.agent_name},
            "state": request.state,
            "answer": request.answer,
            "answered_by": answered_by_json(request.answered_by),
            "created_at": request.created_at.isoformat(),
            "answered_at": request.answered_at.isoformat() if request.answered_at else None,
            "options": options_json(request.options),
            "multiple": request.multiple,
            "choices": list(request.choices),
            "to": to_json(request.to),
        },
    }


def build(
    list_waiting: ListWaiting,
    list_answered: ListAnswered,
    domain_errors: DomainErrors,
    reach: Callable[[AuthContext], Collection[int]] = lambda auth: check_reach.board_ids(
        auth.viewer
    ),
) -> SessionTool:
    """The tool over any ListWaiting and ListAnswered: the real use cases
    below, fakes in the unit tests. Only the boards the credential
    reaches are listed (`reach`, K395.2)."""

    def handler(session: McpSession, arguments: JSONObject) -> JSONObject:
        board_id, agent_id = arguments.get("board_id"), arguments.get("agent_id")
        workspace_id, within = session.auth.workspace_id, reach(session.auth)
        if arguments.get("state", "open") == "open":
            if any(name in arguments for name in ANSWERED_ONLY):
                raise ToolError('since, cursor and limit only apply to state "answered".')
            with domain_errors_as_tool_errors(domain_errors):
                waiting = list_waiting(workspace_id, board_id, agent_id, within=within)
            return {"count": waiting.count, "waiting": [_open_json(t) for t in waiting.tasks]}
        with domain_errors_as_tool_errors(domain_errors):
            page = list_answered(
                workspace_id,
                board_id=board_id,
                agent_id=agent_id,
                since=arguments.get("since"),
                cursor=arguments.get("cursor"),
                limit=arguments.get("limit", DEFAULT_ANSWERED_LIMIT),
                within=within,
            )
        return {
            "count": len(page.tasks),
            "waiting": [_answered_json(t) for t in page.tasks],
            "cursor": page.cursor,
            "has_more": page.has_more,
        }

    return SessionTool(
        name="list_waiting",
        description=(
            "Tasks waiting on a human: one entry per open request, oldest first; board_id or"
            " agent_id narrows it. state answered: answers by time, by cursor; dedupe by id."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handler,
    )


TOOL = build(list_waiting_use_case.execute, list_answered_use_case.execute, (BoardError, TaskError))

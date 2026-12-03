"""What an MCP call may name (K395.2 reads, K395.3 writes): every id
argument of a tool is checked against the boards the credential reaches
before the tool runs.

One table, by argument name, instead of a check in each tool: a tool added
later with a known id argument is covered without a line of its own, and
test_reach fails on any id argument this table does not classify. An id
on a board out of reach is answered exactly like an id that does not
exist (the check use cases raise the same domain error), so a caller
cannot tell a private board from a missing one.

Who a write acts as (`as_agent`) is checked the same way, in
acting.acting_agent.
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.exceptions import AgentError
from apps.agents.usecases import check_reach
from apps.boards.domain.access import Viewer
from apps.boards.domain.exceptions import BoardError
from apps.integrations.domain.exceptions import IntegrationError
from apps.mcp.tools.base import JSONObject
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.exceptions import TaskError


def _attachment(viewer: Viewer, raw: str) -> None:
    # A malformed id is the tool's to refuse (attachment_id_argument), as
    # not found too; only a well-formed one names something to check.
    try:
        attachment_id = UUID(raw)
    except ValueError:
        return
    check_reach.attachment(viewer, attachment_id)


# Any: the value is the argument as the schema let it through (an int, or
# the attachment's UUID string).
CHECKED: dict[str, Callable[[Viewer, Any], None]] = {
    "board_id": check_reach.board,
    "column_id": check_reach.column,
    "task_id": check_reach.task,
    "agent_id": check_reach.agent,
    "assignee_agent_id": check_reach.agent,
    "integration_id": check_reach.integration,
    "request_id": check_reach.approval_request,
    "attachment_id": _attachment,
    "assign_agent_id": check_reach.agent,
    "close_column_id": check_reach.column,
    "target_column_id": check_reach.column,
    "column_ids": lambda viewer, ids: _each(check_reach.column, viewer, ids),
    "parent_id": check_reach.task,
    "task_ids": lambda viewer, ids: _each(check_reach.task, viewer, ids),
    "depends_on": lambda viewer, ids: _each(check_reach.task, viewer, ids),
    "tag_id": check_reach.tag,
}

# Id arguments of read tools that need no check of their own, and why.
UNCHECKED: dict[str, str] = {
    "assignee_person_id": "people are of the workspace, not of a board (K395, list_people)",
    "tag_ids": (
        "list_tasks' filter and create_task's tags, both with a checked board_id; the use"
        " cases refuse a tag of another board (TagNotOnBoard)"
    ),
    "person_id": (
        "people are of the workspace; assign_task refuses a person who does not open the"
        " task's board (AssigneeHasNoAccess), and unassign only removes"
    ),
    "to_person_id": (
        "people are of the workspace; request_approval refuses a person who does not open"
        " the task's board, with one message for every case (K413, ApprovalRecipientNotAllowed)"
    ),
    "event_id": "the caller's idempotency key, not the id of anything on a board",
}

_ERRORS = (AgentError, BoardError, IntegrationError, TaskError)


def _each(check: Callable[[Viewer, int], None], viewer: Viewer, ids: list[int]) -> None:
    for one in ids:
        check(viewer, one)


def check_arguments(auth: AuthContext, arguments: JSONObject) -> None:
    """Raise ToolError, with the not-found message, on the first argument
    naming something on a board out of the credential's reach."""
    with domain_errors_as_tool_errors(_ERRORS):
        for name, check in CHECKED.items():
            value = arguments.get(name)
            if value is not None:
                check(auth.viewer, value)

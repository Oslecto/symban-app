from collections import defaultdict

from apps.boards.domain.exceptions import BoardError
from apps.boards.domain.links import board_path
from apps.boards.usecases import get_board, list_board_fields, list_columns
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.field_json import field_json
from apps.mcp.tools.list_tasks import INPUT_SCHEMA as LIST_TASKS_SCHEMA
from apps.mcp.tools.list_tasks import fields_json
from apps.mcp.tools.ports import (
    assignee_json,
    blocked_by_json,
    domain_errors_as_tool_errors,
    last_activity_json,
    progress_json,
)
from apps.tasks.domain.cards import TaskCard
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import list_task_cards, list_task_fields
from core.canonical import public_url


def _card_json(card: TaskCard, values: JSONObject | None, *, compact: bool) -> JSONObject:
    card_json: JSONObject = {
        "id": card.id,
        "key": card.key,
        "title": card.title,
        "assignees": [assignee_json(assignee) for assignee in card.assignees],
        "parent_id": card.parent_id,
        "progress": progress_json(card.progress),
        **last_activity_json(card.last_activity_at, stalled=card.stalled),
        # K85.3: what the card's paperclip shows (list_attachments has them).
        "attachment_count": card.attachment_count,
        **blocked_by_json(card.blocked_by),
        **fields_json(values),
    }
    if compact:
        del card_json["progress"], card_json["attachment_count"]
    return card_json


def _get_board(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    # The same three use cases as the board view, so an agent reads the board
    # a person sees (ADR-001).
    column_id = arguments.get("column_id")
    compact = arguments.get("compact", False)
    # Without limit and cursor, the answer is the one from before K203.5.
    paged = "limit" in arguments or "cursor" in arguments
    with domain_errors_as_tool_errors((BoardError, TaskError)):
        board = get_board.execute(scope.workspace_id, arguments["board_id"])
        columns = list_columns.execute(scope.workspace_id, board.id)
        fields = list_board_fields.execute(scope.workspace_id, board.id)
        values = list_task_fields.execute(scope.workspace_id, board.id)
        page = list_task_cards.page(
            scope.workspace_id,
            board.id,
            column_id,
            compact=compact,
            limit=arguments.get("limit"),
            cursor=arguments.get("cursor"),
            q=arguments.get("q", ""),
        )
    cards_by_column: dict[int, list[JSONObject]] = defaultdict(list)
    for card in page.tasks:
        cards_by_column[card.column_id].append(
            _card_json(card, values.get(card.id), compact=compact)
        )
    result: JSONObject = {
        "board": {
            "id": board.id,
            "name": board.name,
            "key_prefix": board.key_prefix,
            "archived": board.archived_at is not None,
            # K345: the board's page, to link to it with its name.
            "url": public_url(board_path(board.id, board.name)),
        },
        "fields": [field_json(field) for field in fields],
        "columns": [
            {
                "id": column.id,
                "name": column.name,
                "position": column.position,
                "is_trigger": column.is_trigger,
                "tasks": cards_by_column[column.id],
            }
            for column in columns
            if column_id in (None, column.id)
        ],
    }
    if paged:
        result |= {"next_cursor": page.next_cursor, "has_more": page.has_more}
    return result


# list_tasks' own words, so the two tools page and narrow alike.
_LIST_TASKS = LIST_TASKS_SCHEMA["properties"]

TOOL = ReadTool(
    name="get_board",
    description=(
        "Board: columns left to right, tasks top to bottom: assignees with status, "
        "parent_id, progress, last_activity_at, stalled (working, quiet >30m)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
            "column_id": _LIST_TASKS["column_id"],
            "compact": {"type": "boolean", "description": "Leave out progress and attachments."},
            "limit": _LIST_TASKS["limit"],
            "cursor": _LIST_TASKS["cursor"],
            # K443: the board's search box (matches_search). No description:
            # The owner's choice in request 787 (apps/mcp/test_tool_budget.py).
            "q": {"type": "string"},
        },
        "required": ["board_id"],
        "additionalProperties": False,
    },
    handler=_get_board,
)

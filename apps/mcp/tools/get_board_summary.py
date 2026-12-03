from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors, via_json
from apps.tasks.domain.board_summaries import AttentionCard
from apps.tasks.domain.unattended import Unattended, Wait
from apps.tasks.usecases import get_board_summary


def _card_json(card: AttentionCard) -> JSONObject:
    return {
        "id": card.id,
        "key": card.key,
        "title": card.title,
        "column_id": card.column_id,
        "agents": [
            {
                "id": agent.id,
                "name": agent.name,
                "status": agent.status.value,
                "via": via_json(agent.via),
            }
            for agent in card.agents
        ],
        "stalled": card.stalled,
        "waiting": card.waiting,
    }


def _unattended_json(unattended: Unattended | None) -> JSONObject | None:
    """Since K346 only the board's agents decide it, so `reason` is always
    "idle" and `task_ids` always empty: both kept for callers written
    before, the waiting cards are `waiting_for_agent`."""
    if unattended is None:
        return None
    return {"reason": "idle", "since": unattended.since.isoformat(), "task_ids": []}


def _wait_json(wait: Wait) -> JSONObject:
    return {"id": wait.task_id, "key": wait.key, "since": wait.since.isoformat()}


def _get_board_summary(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError,)):
        summary = get_board_summary.execute(scope.workspace_id, arguments["board_id"])
    last_agent_at = summary.last_agent_activity_at
    return {
        "board": {"id": summary.board_id, "name": summary.board_name},
        "version": summary.version,
        "cursor": summary.cursor,
        "columns": [
            {"id": column.id, "name": column.name, "count": column.count}
            for column in summary.columns
        ],
        "attention": [_card_json(card) for card in summary.attention],
        "attention_more": summary.attention_more,
        # K212.3: cards with a dependency not in the last column yet.
        "blocked": [
            {
                "id": card.id,
                "key": card.key,
                "column_id": card.column_id,
                "blocked_by": list(card.blocked_by),
            }
            for card in summary.blocked
        ],
        "blocked_more": summary.blocked_more,
        "last_agent_activity_at": None if last_agent_at is None else last_agent_at.isoformat(),
        "unattended": _unattended_json(summary.unattended),
        # K346: the cards that waited for an agent over 2 h, oldest first.
        "waiting_for_agent": [_wait_json(wait) for wait in summary.waiting_for_agent],
        "waiting_for_agent_more": summary.waiting_for_agent_more,
    }


TOOL = ReadTool(
    name="get_board_summary",
    description=(
        "A board in a few lines: column counts, up to 25 cards needing attention, last agent "
        "activity, unattended (no agent in 6 h), cards waiting for an agent, and "
        "get_board_version's version and cursor."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
        },
        "required": ["board_id"],
        "additionalProperties": False,
    },
    handler=_get_board_summary,
)

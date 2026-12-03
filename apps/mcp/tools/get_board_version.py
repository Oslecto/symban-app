from django.conf import settings
from django.urls import reverse

from apps.boards.domain.exceptions import BoardError
from apps.boards.usecases import get_watch_key
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.usecases import get_board_version


def _get_board_version(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    # The same use case the open board page polls (K38). A read takes no
    # as_agent, so `changes` counts everyone's entries after `since`.
    with domain_errors_as_tool_errors((BoardError,)):
        result = get_board_version.execute(
            scope.workspace_id, arguments["board_id"], arguments.get("since")
        )
        key = get_watch_key.execute(scope.workspace_id, arguments["board_id"])
    # K291: attention_version moves only on a person's or an integration's
    # action, not an agent's; the public URL answers both versions with no
    # token, for a script that wakes the agent. Output only: tools/list is
    # unchanged.
    path = reverse("tasks:watch_version", args=[arguments["board_id"], key])
    return {
        "version": result.version,
        "cursor": result.cursor,
        "changes": result.changes,
        "attention_version": result.attention_version,
        "watch_url": f"{settings.PUBLIC_BASE_URL}{path}",
    }


TOOL = ReadTool(
    name="get_board_version",
    description=(
        "A board's version; it changes whenever what the board shows changes, so compare it "
        "instead of re-reading. cursor, passed back as since, counts newer entries."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
            "since": {
                "type": "integer",
                "minimum": 0,
                "description": "A cursor from an earlier call.",
            },
        },
        "required": ["board_id"],
        "additionalProperties": False,
    },
    handler=_get_board_version,
)

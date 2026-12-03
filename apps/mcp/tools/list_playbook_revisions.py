from apps.mcp.agent import McpSession
from apps.mcp.tools.base import JSONObject, SessionTool
from apps.mcp.tools.playbook_json import (
    BOARD_ID_PROPERTY,
    KEEP_RUNNING_PROPERTY,
    board_json,
    keep_running_layer,
    playbook_board,
    summary_json,
)
from apps.playbooks.usecases import list_playbook_revisions


def _list(session: McpSession, arguments: JSONObject) -> JSONObject:
    board = playbook_board(session.auth, arguments)
    document, person_id = keep_running_layer(session.auth, arguments)
    summaries = []
    if board is not None:
        summaries = list_playbook_revisions.execute(
            session.auth.workspace_id,
            arguments.get("limit"),
            arguments.get("before_version"),
            board_id=board.id,
            document=document,
            person_id=person_id,
        )
    return {
        "revisions": [summary_json(summary) for summary in summaries],
        "board": board_json(board),
    }


TOOL = SessionTool(
    name="list_playbook_revisions",
    description=(
        "A board's playbook history, newest first: who saved each version, when, its size "
        "and lines changed. No text: get_playbook(version)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "limit": {
                "type": "integer",
                "minimum": 1,
                "description": "How many versions (20 when omitted, never more than 50).",
            },
            "before_version": {
                "type": "integer",
                "minimum": 1,
                "description": "Only versions below this one: the next page.",
            },
            "board_id": BOARD_ID_PROPERTY,
            "keep_running": KEEP_RUNNING_PROPERTY,
        },
        "additionalProperties": False,
    },
    handler=_list,
)

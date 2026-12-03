from apps.boards.usecases import keep_it_running
from apps.mcp.agent import McpSession
from apps.mcp.tools.base import JSONObject, SessionTool
from apps.mcp.tools.playbook_json import (
    BOARD_ID_PROPERTY,
    KEEP_RUNNING_PROPERTY,
    board_json,
    keep_running_layer,
    playbook_board,
    revision_json,
)
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.playbooks.domain.entities import KEEP_RUNNING_MAX_LENGTH, PLAYBOOK_MAX_LENGTH, Document
from apps.playbooks.domain.exceptions import PlaybookError
from apps.playbooks.usecases import get_playbook


def _get(session: McpSession, arguments: JSONObject) -> JSONObject:
    board = playbook_board(session.auth, arguments)
    document, person_id = keep_running_layer(session.auth, arguments)
    workspace_id = session.auth.workspace_id
    revision = None
    if board is not None:
        with domain_errors_as_tool_errors((PlaybookError,)):
            revision = get_playbook.execute(
                workspace_id,
                arguments.get("version"),
                board_id=board.id,
                document=document,
                person_id=person_id,
            )
    if document is Document.PLAYBOOK:
        return {**revision_json(revision, PLAYBOOK_MAX_LENGTH), "board": board_json(board)}
    result = {**revision_json(revision, KEEP_RUNNING_MAX_LENGTH), "board": board_json(board)}
    if board is not None and "version" not in arguments:
        # K438: the whole message that applies to the credential, as the
        # board menu shows it to its person (K438.2: with their own layer).
        result["text"] = keep_it_running.execute(
            workspace_id, board.id, person_id=session.auth.person_id
        ).text
    return result


TOOL = SessionTool(
    name="get_playbook",
    description=(
        "A board's playbook: the Markdown rules its people and agents follow. Read it before"
        " your first write. version 0 = none yet; version reads an older one."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "version": {
                "type": "integer",
                "minimum": 1,
                "description": "An older version to read. Omit it for the current one.",
            },
            "board_id": BOARD_ID_PROPERTY,
            "keep_running": KEEP_RUNNING_PROPERTY,
        },
        "additionalProperties": False,
    },
    handler=_get,
)

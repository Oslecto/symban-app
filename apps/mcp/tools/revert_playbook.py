from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, CredentialWriteTool, JSONObject, with_as_agent
from apps.mcp.tools.playbook_json import (
    BASE_VERSION_PROPERTY,
    BOARD_ID_PROPERTY,
    KEEP_RUNNING_PROPERTY,
    board_json,
    keep_running_layer,
    playbook_board,
)
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.playbooks.domain.exceptions import PlaybookError
from apps.playbooks.usecases import revert_playbook

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "to_version": {
            "type": "integer",
            "minimum": 1,
            "description": "The version whose text to restore (list_playbook_revisions).",
        },
        "base_version": BASE_VERSION_PROPERTY,
        "board_id": BOARD_ID_PROPERTY,
        "keep_running": KEEP_RUNNING_PROPERTY,
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["to_version", "event_id"],
    "additionalProperties": False,
}


def _revert(agent: AuthenticatedAgent, auth: AuthContext, arguments: JSONObject) -> JSONObject:
    # The same use case as "Restore this version" on the playbook page.
    board = playbook_board(auth, arguments)
    document, person_id = keep_running_layer(auth, arguments)
    with domain_errors_as_tool_errors((PlaybookError, AgentError)):
        result = revert_playbook.execute(
            agent.workspace_id,
            arguments["to_version"],
            base_version=arguments.get("base_version"),
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
            board_id=None if board is None else board.id,
            document=document,
            person_id=person_id,
        )
    return {**result.to_json(), "board": board_json(board)}


TOOL = CredentialWriteTool(
    name="revert_playbook",
    description=(
        "Save an older version's text as the board's next playbook version, by you "
        "(reverted_from_version). History is never rewritten."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_revert,
)

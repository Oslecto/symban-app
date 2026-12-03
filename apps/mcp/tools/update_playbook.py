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
from apps.playbooks.usecases import update_playbook

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "content": {
            "type": "string",
            "description": "The whole new playbook, Markdown, up to 20000 characters.",
        },
        "base_version": BASE_VERSION_PROPERTY,
        "board_id": BOARD_ID_PROPERTY,
        "keep_running": KEEP_RUNNING_PROPERTY,
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["content", "event_id"],
    "additionalProperties": False,
}


def _update(agent: AuthenticatedAgent, auth: AuthContext, arguments: JSONObject) -> JSONObject:
    # The same use case as the playbook page (ADR-001), on the board
    # get_playbook reads by default (K57.2).
    board = playbook_board(auth, arguments)
    document, person_id = keep_running_layer(auth, arguments)
    with domain_errors_as_tool_errors((PlaybookError, AgentError)):
        result = update_playbook.execute(
            agent.workspace_id,
            arguments["content"],
            base_version=arguments.get("base_version"),
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
            board_id=None if board is None else board.id,
            document=document,
            person_id=person_id,
        )
    return {**result.to_json(), "board": board_json(board)}


TOOL = CredentialWriteTool(
    name="update_playbook",
    description=(
        "Save content as the board's next playbook version, by you; no approval, every "
        "version kept. The same text saves nothing (changed: false)."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_update,
)

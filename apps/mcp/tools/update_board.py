from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError, RemovedFieldRetyped
from apps.boards.usecases import update_board
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import (
    EVENT_ID_PROPERTY,
    JSONObject,
    ToolError,
    WriteTool,
    with_as_agent,
)
from apps.mcp.tools.field_json import FIELDS_PROPERTY, field_inputs, field_json
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _update_board(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError, AgentError)):
        try:
            board = update_board.execute(
                agent.workspace_id,
                arguments["board_id"],
                arguments.get("name"),
                archived=arguments.get("archived"),
                fields=None if "fields" not in arguments else field_inputs(arguments["fields"]),
                drop_old_values=arguments.get("drop_old_values", False),
                rotate_watch_url=arguments.get("rotate_watch_url", False),
                actor=Actor.agent(agent.id),
                event=agent_event(agent.id, arguments["event_id"]),
            )
        except RemovedFieldRetyped as exc:
            # The settings page confirms with a button; an agent, with the flag.
            raise ToolError(f"{exc} Send drop_old_values: true to add it anyway.") from exc
    result: JSONObject = {
        "board": {"id": board.id, "name": board.name, "archived": board.archived},
        "changed": board.changed,
    }
    if board.fields is not None:
        result["fields"] = [field_json(field) for field in board.fields]
    return result


TOOL = WriteTool(
    name="update_board",
    description=(
        "Rename, (un)archive a board, set its card fields or rotate its watch_url "
        "(get_board_version). changed: false when already so."
    ),
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
                "name": {
                    "type": "string",
                    "description": "New name, unique in the workspace.",
                },
                "archived": {"type": "boolean"},
                "fields": FIELDS_PROPERTY,
                "drop_old_values": {"type": "boolean"},
                "rotate_watch_url": {"type": "boolean"},
                "event_id": EVENT_ID_PROPERTY,
            },
            "required": ["board_id", "event_id"],
            "additionalProperties": False,
        }
    ),
    handler=_update_board,
)

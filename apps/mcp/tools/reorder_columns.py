from apps.agents.domain.actors import Actor
from apps.boards.domain.exceptions import BoardError
from apps.boards.usecases import reorder_columns
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import column_json, domain_errors_as_tool_errors


def _reorder_columns(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError,)):
        columns = reorder_columns.execute(
            agent.workspace_id,
            arguments["board_id"],
            arguments["column_ids"],
            actor=Actor.agent(agent.id),
        )
    return {"columns": [column_json(column) for column in columns]}


TOOL = WriteTool(
    name="reorder_columns",
    description=("Order a board's columns left to right; name every column once."),
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "board_id": {"type": "integer", "minimum": 1, "description": "From list_boards."},
                "column_ids": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 1},
                    "description": "Every column id of the board, left to right.",
                },
            },
            "required": ["board_id", "column_ids"],
            "additionalProperties": False,
        }
    ),
    handler=_reorder_columns,
)

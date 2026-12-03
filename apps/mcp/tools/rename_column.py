from apps.agents.domain.actors import Actor
from apps.boards.domain.exceptions import BoardError
from apps.boards.usecases import rename_column
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import column_json, domain_errors_as_tool_errors


def _rename_column(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError,)):
        column = rename_column.execute(
            agent.workspace_id,
            arguments["column_id"],
            arguments["name"],
            actor=Actor.agent(agent.id),
        )
    return {"column": column_json(column)}


TOOL = WriteTool(
    name="rename_column",
    description="Rename a column.",
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "column_id": {"type": "integer", "minimum": 1, "description": "From get_board."},
                "name": {"type": "string", "minLength": 1},
            },
            "required": ["column_id", "name"],
            "additionalProperties": False,
        }
    ),
    handler=_rename_column,
)

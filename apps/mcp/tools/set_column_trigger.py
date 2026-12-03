from apps.agents.domain.actors import Actor
from apps.boards.domain.exceptions import BoardError
from apps.boards.usecases import set_column_trigger
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _set_column_trigger(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError,)):
        column = set_column_trigger.execute(
            agent.workspace_id,
            arguments["column_id"],
            is_trigger=arguments["is_trigger"],
            actor=Actor.agent(agent.id),
        )
    return {"column": {"id": column.id, "name": column.name, "is_trigger": column.is_trigger}}


TOOL = WriteTool(
    name="set_column_trigger",
    description=(
        "Make a column a trigger (true) or not: a task entering it notifies its assigned "
        "agents by webhook, except the one that moved it."
    ),
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "column_id": {"type": "integer", "minimum": 1},
                "is_trigger": {"type": "boolean"},
            },
            "required": ["column_id", "is_trigger"],
            "additionalProperties": False,
        }
    ),
    handler=_set_column_trigger,
)

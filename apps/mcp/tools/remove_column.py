from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.boards.usecases import remove_column
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _remove_column(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((BoardError, AgentError)):
        removed = remove_column.execute(
            agent.workspace_id,
            arguments["column_id"],
            arguments.get("target_column_id"),
            agent_event(agent.id, arguments["event_id"]),
            actor=Actor.agent(agent.id),
        )
    return {
        "removed": {
            "column_id": removed.column_id,
            "target_column_id": removed.target_column_id,
            "moved_task_ids": list(removed.moved_task_ids),
        }
    }


TOOL = WriteTool(
    name="remove_column",
    description=(
        "Remove a column; a board keeps one. Tasks are never deleted: with tasks it needs "
        "target_column_id (same board), where they go to the bottom."
    ),
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "column_id": {"type": "integer", "minimum": 1, "description": "From get_board."},
                "target_column_id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Where its tasks go. Required when the column has tasks.",
                },
                "event_id": EVENT_ID_PROPERTY,
            },
            "required": ["column_id", "event_id"],
            "additionalProperties": False,
        }
    ),
    handler=_remove_column,
)

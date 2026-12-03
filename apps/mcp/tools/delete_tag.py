from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import delete_tag

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "tag_id": {"type": "integer", "minimum": 1},
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["tag_id", "event_id"],
    "additionalProperties": False,
}


def _delete_tag(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((TaskError, BoardError, AgentError)):
        deleted = delete_tag.execute(
            agent.workspace_id,
            arguments["tag_id"],
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"deleted": True, "removed_from_tasks": deleted.removed_from_tasks}


TOOL = WriteTool(
    name="delete_tag",
    description=(
        "Delete a tag from the board and every task; no confirm step. Returns {deleted, "
        "removed_from_tasks}. Errors: Tag not found."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_delete_tag,
)

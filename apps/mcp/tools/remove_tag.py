from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors, tag_json
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import remove_tag

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "tag_id": {"type": "integer", "minimum": 1},
    },
    "required": ["task_id", "tag_id"],
    "additionalProperties": False,
}


def _remove_tag(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        tags = remove_tag.execute(
            agent.workspace_id,
            arguments["task_id"],
            arguments["tag_id"],
            actor=Actor.agent(agent.id),
        )
    return {"tags": [tag_json(tag) for tag in tags]}


TOOL = WriteTool(
    name="remove_tag",
    description=(
        "Detach a tag; returns the task's tags. Not attached: no change. Errors: "
        "tag_not_on_board, Task not found."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_remove_tag,
)

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors, tag_json
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import add_tag

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "tag_id": {
            "type": "integer",
            "minimum": 1,
            "description": "From list_tags of the task's board.",
        },
    },
    "required": ["task_id", "tag_id"],
    "additionalProperties": False,
}


def _add_tag(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        tags = add_tag.execute(
            agent.workspace_id,
            arguments["task_id"],
            arguments["tag_id"],
            actor=Actor.agent(agent.id),
        )
    return {"tags": [tag_json(tag) for tag in tags]}


TOOL = WriteTool(
    name="add_tag",
    description=(
        "Attach a tag; returns the task's tags. Already attached: no change. At most 20 per "
        "task. Errors: tag_not_on_board, task_tag_limit, Task not found."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_add_tag,
)

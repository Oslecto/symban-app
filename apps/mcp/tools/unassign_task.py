from apps.agents.domain.actors import Actor
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import (
    ASSIGNEE_PROPERTIES,
    assignee_argument,
    domain_errors_as_tool_errors,
)
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import unassign_task

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": ASSIGNEE_PROPERTIES,
    "required": ["task_id"],
    "additionalProperties": False,
}


def _unassign(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    assignee, assignee_json = assignee_argument(arguments)
    with domain_errors_as_tool_errors((TaskError,)):
        unassign_task.execute(
            agent.workspace_id, arguments["task_id"], assignee, actor=Actor.agent(agent.id)
        )
    return {"task_id": arguments["task_id"], "assignee": assignee_json}


TOOL = WriteTool(
    name="unassign_task",
    description=(
        "Remove a person or an agent (one of person_id, agent_id) from a task, with the "
        "agent's status on it. Not assigned: no change."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_unassign,
)

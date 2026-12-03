from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentArchived
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import (
    ASSIGNEE_PROPERTIES,
    assignee_argument,
    domain_errors_as_tool_errors,
)
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import assign_task

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        **ASSIGNEE_PROPERTIES,
        "replace": {
            "type": "boolean",
            "description": "Default false. true, with agent_id: drops the other agents.",
        },
    },
    "required": ["task_id"],
    "additionalProperties": False,
}


def _assign(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    assignee, assignee_json = assignee_argument(arguments)
    with domain_errors_as_tool_errors((TaskError, AgentArchived)):
        assign_task.execute(
            agent.workspace_id,
            arguments["task_id"],
            assignee,
            actor=Actor.agent(agent.id),
            replace=arguments.get("replace", False),
        )
    return {"task_id": arguments["task_id"], "assignee": assignee_json}


TOOL = WriteTool(
    name="assign_task",
    description=(
        "Assign a person or an agent (one of person_id, agent_id) to a task. An agent other "
        "than you is notified by webhook. Already assigned: no change."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_assign,
)

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors, task_json
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import set_task_parent

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "parent_id": {
            "type": ["integer", "null"],
            "minimum": 1,
            "description": ("A task of the same board that is not a subtask; null detaches."),
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_id", "parent_id", "event_id"],
    "additionalProperties": False,
}


def _set(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the task modal's Parent picker (ADR-001, K54.4).
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        task = set_task_parent.execute(
            agent.workspace_id,
            arguments["task_id"],
            arguments["parent_id"],
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"task": task_json(task)}


TOOL = WriteTool(
    name="set_task_parent",
    description=(
        "Make a task a subtask of another of its board, change its parent, or detach it "
        "(parent_id null). One level: a subtask has no subtasks."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_set,
)

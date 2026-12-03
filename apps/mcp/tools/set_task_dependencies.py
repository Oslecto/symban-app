from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import dependency_json, domain_errors_as_tool_errors
from apps.tasks.domain.dependencies import MAX_DEPENDENCIES, is_blocked
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import set_task_dependencies

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "depends_on": {
            "type": "array",
            "items": {"type": "integer", "minimum": 1},
            "maxItems": MAX_DEPENDENCIES,
            "description": "Every task of the board it waits on; replaces the list, [] clears.",
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_id", "depends_on", "event_id"],
    "additionalProperties": False,
}


def _set(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the detail's "Depends on" block (ADR-001, K212).
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        dependencies = set_task_dependencies.execute(
            agent.workspace_id,
            arguments["task_id"],
            arguments["depends_on"],
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {
        "task_id": arguments["task_id"],
        "depends_on": [dependency_json(dependency) for dependency in dependencies],
        "blocked": is_blocked(dependencies),
    }


TOOL = WriteTool(
    name="set_task_dependencies",
    description=(
        "Set the tasks a task depends on: it waits until they reach the board's last column. "
        "Same board; not itself, its parent or a cycle."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_set,
)

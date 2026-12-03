from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, ToolError, WriteTool, with_as_agent
from apps.mcp.tools.ports import (
    COLUMN_NAME_PROPERTY,
    column_argument,
    domain_errors_as_tool_errors,
    task_json,
)
from apps.mcp.tools.set_agent_status import AGENT_STATUSES
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.statuses import parse_agent_status
from apps.tasks.domain.timeline import entry_json
from apps.tasks.usecases import transition_task

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "column_id": {"type": "integer", "minimum": 1},
        "column_name": COLUMN_NAME_PROPERTY,
        "comment": {"type": "string", "minLength": 1},
        "position": {"type": "integer", "minimum": 0, "description": "0 = top; omit = bottom."},
        "assign_agent_id": {"type": "integer", "minimum": 1},
        "status": {"type": "string", "enum": AGENT_STATUSES},
        "replace": {
            "type": "boolean",
            "description": "Default true: assign_agent_id replaces the other agents.",
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_id", "comment", "event_id"],
    "additionalProperties": False,
}


def _transition(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    column = column_argument(arguments)
    if column is None:
        raise ToolError("Give exactly one of column_id or column_name.")
    status = arguments.get("status")
    with domain_errors_as_tool_errors((TaskError, BoardError, AgentError)):
        result = transition_task.execute(
            agent.workspace_id,
            arguments["task_id"],
            column,
            arguments["comment"],
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
            position=arguments.get("position"),
            assign_agent_id=arguments.get("assign_agent_id"),
            status=None if status is None else parse_agent_status(status),
            replace=arguments.get("replace", True),
        )
    where = {"id": result.task.column.id, "name": result.task.column.name}
    return {
        "task": {**task_json(result.task), "column": where},
        "comment": entry_json(result.comment),
        "assigned_agent_id": arguments.get("assign_agent_id"),
        "status": status,
    }


# Agent-only shortcut over move_tasks, add_comment, assign_task and
# set_agent_status (docs/mcp-parity.md, "Agent-only tools").
TOOL = WriteTool(
    name="transition_task",
    description=(
        "Pass a task on in one all-or-nothing call: comment, move (column_id or column_name), "
        "optionally assign an agent and set your status."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_transition,
)

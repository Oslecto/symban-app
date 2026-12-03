from typing import Protocol

from apps.agents.domain.actors import Actor
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import DomainErrors, domain_errors_as_tool_errors
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.domain.statuses import AgentStatus, parse_agent_status
from apps.tasks.usecases import set_agent_status as set_agent_status_use_case

# The per-agent statuses of K1.3, from the domain. 'waiting' is not one:
# 'Waiting on you' comes from the task's open approval request (#22).
AGENT_STATUSES = [status.value for status in AgentStatus]


class SetAgentStatus(Protocol):
    """Set the status of the call's `as_agent` on a task it is assigned to
    (K31.3). That agent is both who acts and whose status changes.

    Mirrors state, so a replay ends in the same state. Raises a domain error
    when the agent is not assigned to the task or the task is not in its
    workspace.
    """

    def __call__(self, agent_id: int, task_id: int, status: str, message: str) -> None: ...


INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "status": {"type": "string", "enum": AGENT_STATUSES},
        "message": {
            "type": "string",
            "description": "Optional: why, shown on the task's timeline with the change.",
        },
    },
    "required": ["task_id", "status"],
    "additionalProperties": False,
}


def build(set_agent_status: SetAgentStatus, domain_errors: DomainErrors) -> WriteTool:
    """The tool over any SetAgentStatus: the real use case below, a fake in
    the unit tests."""

    def handler(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
        with domain_errors_as_tool_errors(domain_errors):
            set_agent_status(
                agent.id, arguments["task_id"], arguments["status"], arguments.get("message", "")
            )
        return {"task_id": arguments["task_id"], "status": arguments["status"]}

    return WriteTool(
        name="set_agent_status",
        description=(
            "Set your status (as_agent) on a task you are assigned to: working, stopped, "
            "error or none, with an optional message."
        ),
        input_schema=with_as_agent(INPUT_SCHEMA),
        handler=handler,
    )


def _set_agent_status(agent_id: int, task_id: int, status: str, message: str) -> None:
    # The schema enum already narrows `status`; parsing again keeps the
    # domain the one judge of what a status is.
    set_agent_status_use_case.execute(
        Actor.agent(agent_id), task_id, parse_agent_status(status), message
    )


TOOL = build(_set_agent_status, (TaskError,))

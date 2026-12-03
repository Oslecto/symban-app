from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.usecases import archive_agent
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.agent_json import AGENT_ID_PROPERTY, agent_errors, agent_json
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {"agent_id": AGENT_ID_PROPERTY, "event_id": EVENT_ID_PROPERTY},
    "required": ["agent_id", "event_id"],
    "additionalProperties": False,
}


def _archive(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as Archive on the agents page (ADR-001).
    agent_id = arguments["agent_id"]
    with agent_errors(agent_id):
        result = archive_agent.execute(
            agent.workspace_id,
            agent_id,
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {
        "agent": agent_json(result.agent),
        "changed": result.changed,
        "unassigned_task_ids": list(result.unassigned_task_ids),
        "withdrawn_request_ids": list(result.withdrawn_request_ids),
    }


TOOL = WriteTool(
    name="archive_agent",
    description=(
        "Archive an agent of your board, never yourself nor the webhook manager: unlisted, "
        "unassignable, token off. Unassigns its open tasks, withdraws its requests."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_archive,
)

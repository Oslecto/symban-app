from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.playbook_json import (
    AGENT_ID_PROPERTY,
    BASE_VERSION_PROPERTY,
    role_errors,
)
from apps.playbooks.usecases import update_agent_role

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "agent_id": AGENT_ID_PROPERTY,
        "content": {
            "type": "string",
            "description": "The whole new role, Markdown, up to 10000 characters.",
        },
        "base_version": BASE_VERSION_PROPERTY,
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["agent_id", "content", "event_id"],
    "additionalProperties": False,
}


def _update(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the agent's role page (ADR-001).
    agent_id = arguments["agent_id"]
    with role_errors(agent_id):
        result = update_agent_role.execute(
            agent.workspace_id,
            agent_id,
            arguments["content"],
            base_version=arguments.get("base_version"),
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return result.to_json()


TOOL = WriteTool(
    name="update_agent_role",
    description=(
        "Save content as the next role version of an agent of your board, by you; no "
        "approval, every version kept. The same text saves nothing (changed: false)."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_update,
)

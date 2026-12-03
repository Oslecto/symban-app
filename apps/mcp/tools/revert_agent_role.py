from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.playbook_json import (
    AGENT_ID_PROPERTY,
    BASE_VERSION_PROPERTY,
    role_errors,
)
from apps.playbooks.usecases import revert_agent_role

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "agent_id": AGENT_ID_PROPERTY,
        "to_version": {
            "type": "integer",
            "minimum": 1,
            "description": "The version whose text to restore (list_agent_role_revisions).",
        },
        "base_version": BASE_VERSION_PROPERTY,
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["agent_id", "to_version", "event_id"],
    "additionalProperties": False,
}


def _revert(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    agent_id = arguments["agent_id"]
    with role_errors(agent_id):
        result = revert_agent_role.execute(
            agent.workspace_id,
            agent_id,
            arguments["to_version"],
            base_version=arguments.get("base_version"),
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return result.to_json()


TOOL = WriteTool(
    name="revert_agent_role",
    description=(
        "Save an older version's text as the agent's next role version, by you "
        "(reverted_from_version). History is never rewritten."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_revert,
)

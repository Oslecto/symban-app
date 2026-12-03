from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.integrations.usecases import set_integration_enabled
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.integration_json import (
    INTEGRATION_ERRORS,
    INTEGRATION_ID_PROPERTY,
    integration_json,
)
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _set(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors(INTEGRATION_ERRORS):
        result = set_integration_enabled.execute(
            agent.workspace_id,
            arguments["integration_id"],
            arguments["enabled"],
            agent_event(agent.id, arguments["event_id"]),
            actor=Actor.agent(agent.id),
        )
    return {"integration": integration_json(result.integration), "changed": result.changed}


TOOL = WriteTool(
    name="set_integration_enabled",
    description=(
        "Turn an integration of your board on or off. On, it accepts deliveries once a "
        "person set its secret. changed: false when already so."
    ),
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "integration_id": INTEGRATION_ID_PROPERTY,
                "enabled": {"type": "boolean"},
                "event_id": EVENT_ID_PROPERTY,
            },
            "required": ["integration_id", "enabled", "event_id"],
            "additionalProperties": False,
        }
    ),
    handler=_set,
)

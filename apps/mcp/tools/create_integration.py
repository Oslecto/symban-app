from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.integrations.domain.entities import Preset
from apps.integrations.domain.validators import CREATABLE_PRESETS
from apps.integrations.usecases import create_integration
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.integration_json import INTEGRATION_ERRORS, integration_json
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _create(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the integrations page (ADR-001, ADR-002).
    with domain_errors_as_tool_errors(INTEGRATION_ERRORS):
        integration = create_integration.execute(
            agent.workspace_id,
            arguments["column_id"],
            arguments["name"],
            arguments.get("preset", Preset.GENERIC_JSON.value),
            agent_event(agent.id, arguments["event_id"]),
            actor=Actor.agent(agent.id),
        )
    return {"integration": integration_json(integration)}


TOOL = WriteTool(
    name="create_integration",
    description=(
        "Create an integration: deliveries become tasks in column_id. Starts needs_secret (a"
        " person sets it in the UI); form and signups start on, email needs_address."
    ),
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "column_id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "Where new tasks go (get_board); its board is the "
                    "integration's.",
                },
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Author shown on the timeline. Unique on the board; at most 40.",
                },
                "preset": {
                    "type": "string",
                    "enum": [preset.value for preset in CREATABLE_PRESETS],
                    "description": (
                        "Delivery source; sets signing, grouping and the starting mapping: "
                        "sentry, github_issues (grouped by issue), typeform, tally (a task per "
                        "response), form (a public form Symban hosts), email (an address), "
                        "generic_json (default: {title}, {description})."
                    ),
                },
                "event_id": EVENT_ID_PROPERTY,
            },
            "required": ["column_id", "name", "event_id"],
            "additionalProperties": False,
        }
    ),
    handler=_create,
)

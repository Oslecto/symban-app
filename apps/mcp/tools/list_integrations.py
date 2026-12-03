from apps.agents.usecases import check_reach
from apps.integrations.usecases import list_integrations
from apps.mcp.agent import McpSession
from apps.mcp.tools.base import JSONObject, SessionTool
from apps.mcp.tools.integration_json import INTEGRATION_ERRORS, integration_json
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _list(session: McpSession, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors(INTEGRATION_ERRORS):
        integrations = list_integrations.execute(
            session.auth.workspace_id,
            arguments.get("board_id"),
            within=check_reach.board_ids(session.auth.viewer),
        )
    return {"integrations": [integration_json(integration) for integration in integrations]}


TOOL = SessionTool(
    name="list_integrations",
    description=(
        "Integrations (external tools whose deliveries become tasks); board_id for one "
        "board. status: on, needs_secret, needs_spam_check, needs_address or off."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "board_id": {
                "type": "integer",
                "minimum": 1,
                "description": "Only this board's integrations (list_boards).",
            },
        },
        "additionalProperties": False,
    },
    handler=_list,
)

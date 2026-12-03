from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.playbook_json import AGENT_ID_PROPERTY, role_errors, role_json
from apps.playbooks.usecases import get_agent_role


def _get(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    agent_id = arguments["agent_id"]
    with role_errors(agent_id):
        role = get_agent_role.execute(scope.workspace_id, agent_id, arguments.get("version"))
    return role_json(role)


TOOL = ReadTool(
    name="get_agent_role",
    description=(
        "An agent's role: Markdown on what it does and must not do. version 0 = none yet; "
        "version reads an older one."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "agent_id": AGENT_ID_PROPERTY,
            "version": {
                "type": "integer",
                "minimum": 1,
                "description": "An older version to read. Omit it for the current one.",
            },
        },
        "required": ["agent_id"],
        "additionalProperties": False,
    },
    handler=_get,
)

from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.playbook_json import AGENT_ID_PROPERTY, role_errors, summary_json
from apps.playbooks.usecases import list_agent_role_revisions


def _list(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    agent_id = arguments["agent_id"]
    with role_errors(agent_id):
        summaries = list_agent_role_revisions.execute(
            scope.workspace_id, agent_id, arguments.get("limit"), arguments.get("before_version")
        )
    return {"revisions": [summary_json(summary) for summary in summaries]}


TOOL = ReadTool(
    name="list_agent_role_revisions",
    description=(
        "An agent's role history, newest first, as list_playbook_revisions. No text: "
        "get_agent_role(agent_id, version)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "agent_id": AGENT_ID_PROPERTY,
            "limit": {
                "type": "integer",
                "minimum": 1,
                "description": "How many versions (20 when omitted, never more than 50).",
            },
            "before_version": {
                "type": "integer",
                "minimum": 1,
                "description": "Only versions below this one: the next page.",
            },
        },
        "required": ["agent_id"],
        "additionalProperties": False,
    },
    handler=_list,
)

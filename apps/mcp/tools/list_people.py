from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.workspaces.usecases import list_members


def _list_people(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    members = list_members.execute(scope.workspace_id, board_id=arguments.get("board_id"))
    return {
        "people": [
            {"id": m.person.id, "name": m.person.display_name, "role": m.role.value}
            for m in members
        ]
    }


TOOL = ReadTool(
    name="list_people",
    description=(
        "People of the workspace by name, with their role (owner or member); board_id for "
        "who opens it. Use their ids to assign tasks."
    ),
    input_schema={
        "type": "object",
        "properties": {"board_id": {"type": "integer", "minimum": 1}},
        "additionalProperties": False,
    },
    handler=_list_people,
)

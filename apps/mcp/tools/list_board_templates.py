from apps.boards.usecases import list_board_templates
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool


def _list_board_templates(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    return {
        "templates": [
            {"key": template.key, "name": template.name, "columns": list(template.columns)}
            for template in list_board_templates.execute()
        ]
    }


TOOL = ReadTool(
    name="list_board_templates",
    description="The templates create_board accepts, with their columns.",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=_list_board_templates,
)

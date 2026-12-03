from apps.integrations.domain.public_form import parse_form_edit
from apps.integrations.usecases import preview_integration
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.integration_json import (
    INTEGRATION_ERRORS,
    INTEGRATION_ID_PROPERTY,
)
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _preview(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors(INTEGRATION_ERRORS):
        result = preview_integration.execute(
            scope.workspace_id,
            arguments["integration_id"],
            arguments["sample_payload"],
            title_template=arguments.get("title_template"),
            description_template=arguments.get("description_template"),
            group_by_template=arguments.get("group_by_template"),
            form=None if "form" not in arguments else parse_form_edit(arguments["form"]),
        )
    return {
        "title": result.title,
        "description": result.description,
        "group": result.group,
        "missing_paths": list(result.missing),
        "rule": {"action": result.action, "event": result.event, "move_to": result.move_to},
    }


TOOL = ReadTool(
    name="preview_integration",
    description=(
        "Render the task a sample delivery would make (title, description, group, "
        "missing_paths, the rule it triggers), creating nothing. Given templates or form apply "
        "to this call only."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "integration_id": INTEGRATION_ID_PROPERTY,
            "sample_payload": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "Delivery JSON as text, at most 256 KB. Form: {subject, details, ...}."
                ),
            },
            "title_template": {"type": "string"},
            "description_template": {"type": "string"},
            "group_by_template": {"type": "string"},
            "form": {
                "type": "object",
                "description": "Unsaved form edit, as update_integration's form.",
            },
        },
        "required": ["integration_id", "sample_payload"],
        "additionalProperties": False,
    },
    handler=_preview,
)

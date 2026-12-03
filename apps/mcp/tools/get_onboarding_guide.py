from apps.boards.domain.exceptions import UnknownProcessArea
from apps.boards.domain.process_models import PROCESS_MODELS, AreaDraft, ProcessModel
from apps.boards.usecases import get_onboarding_guide
from apps.mcp.agent import InWorkspace
from apps.mcp.tools.base import JSONObject, ReadTool
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _area_json(model: ProcessModel) -> JSONObject:
    return {
        "key": model.key,
        "name": model.name,
        "template": model.template,
        "stages": [stage.name for stage in model.stages],
    }


def draft_json(draft: AreaDraft) -> JSONObject:
    model = draft.model
    return {
        **_area_json(model),
        "board_name": model.board_name,
        "stages": [
            {
                "name": stage.name,
                "agent": stage.agent,
                "goal": stage.goal,
                "exit_rule": stage.exit_rule,
            }
            for stage in model.stages
        ],
        "approvals": list(model.approvals),
        "agents": [{"name": agent.name, "color": agent.color} for agent in draft.agents],
        "playbook": draft.playbook,
        "roles": [{"agent": name, "content": content} for name, content in draft.roles],
    }


def _get(scope: InWorkspace, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((UnknownProcessArea,)):
        result = get_onboarding_guide.execute(arguments.get("area"))
    return {
        "guide": result.guide,
        "areas": [_area_json(model) for model in result.areas],
        "area": None if result.area is None else draft_json(result.area),
    }


TOOL = ReadTool(
    name="get_onboarding_guide",
    description=(
        "How to set up a person's process by interview. Read it first when the workspace has"
        " no board or someone asks to set one up. area adds that model."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "area": {
                "type": "string",
                "enum": [model.key for model in PROCESS_MODELS],
                "description": "The area whose model, playbook and roles to include.",
            },
        },
        "additionalProperties": False,
    },
    handler=_get,
)

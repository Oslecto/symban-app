from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors, task_json
from apps.tasks.domain.checklists import ChecklistItemChange
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import set_checklist_item

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "item": {
            "type": "integer",
            "minimum": 0,
            "description": ("Index from 0 of the description's `- [ ]`/`- [x]` items."),
        },
        "item_text": {
            "type": "string",
            "description": (
                "The item's text after `[ ] `, exactly as read; if it differs, no save."
            ),
        },
        "checked": {
            "type": "boolean",
            "description": "The state you want (true = [x]), not a toggle.",
        },
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_id", "item", "item_text", "checked", "event_id"],
    "additionalProperties": False,
}


def _set(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # The same use case as the task modal's checkboxes (ADR-001).
    change = ChecklistItemChange(arguments["item"], arguments["item_text"], arguments["checked"])
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        task = set_checklist_item.execute(
            agent.workspace_id,
            arguments["task_id"],
            change,
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {"task": task_json(task)}


TOOL = WriteTool(
    name="set_checklist_item",
    description=(
        "Check or uncheck one checklist item of a task's description. If the description "
        "changed since you read it, nothing is saved: read it again."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_set,
)

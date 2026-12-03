from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.integrations.domain.edits import (
    AssigneeChange,
    CloseColumnChange,
    parse_integration_edit,
)
from apps.integrations.domain.entities import GroupedDone
from apps.integrations.domain.rules import MAX_ACTION_RULES, Action
from apps.integrations.usecases import update_integration
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.integration_json import (
    EMAIL_PROPERTY,
    FORM_PROPERTY,
    INTEGRATION_ERRORS,
    INTEGRATION_ID_PROPERTY,
    TEMPLATE_HELP,
    integration_json,
)
from apps.mcp.tools.ports import domain_errors_as_tool_errors


def _assignee(arguments: JSONObject) -> AssigneeChange | None:
    # Left out keeps the assignee; null clears it.
    if "assignee_agent_id" not in arguments:
        return None
    return AssigneeChange(arguments["assignee_agent_id"])


def _close_column(arguments: JSONObject) -> CloseColumnChange | None:
    # Left out keeps the closing column; null is the board's last column.
    if "close_column_id" not in arguments:
        return None
    return CloseColumnChange(arguments["close_column_id"])


def _update(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors(INTEGRATION_ERRORS):
        edit = parse_integration_edit(
            name=arguments.get("name"),
            column_id=arguments.get("column_id"),
            title_template=arguments.get("title_template"),
            description_template=arguments.get("description_template"),
            group_by_template=arguments.get("group_by_template"),
            assignee=_assignee(arguments),
            on_grouped_done=arguments.get("on_grouped_done"),
            action_rules=arguments.get("action_rules"),
            close_column=_close_column(arguments),
            form=arguments.get("form"),
            email=arguments.get("email"),
            action_path=arguments.get("action_path"),
        )
        result = update_integration.execute(
            agent.workspace_id,
            arguments["integration_id"],
            edit,
            agent_event(agent.id, arguments["event_id"]),
            actor=Actor.agent(agent.id),
        )
    return {"integration": integration_json(result.integration), "changed": list(result.changed)}


TOOL = WriteTool(
    name="update_integration",
    description=(
        "Edit an integration of your board; omitted fields keep their value. The secret and "
        "email address are set in the UI only. changed lists what changed."
    ),
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {
                "integration_id": INTEGRATION_ID_PROPERTY,
                "name": {
                    "type": "string",
                    "description": "Unique on the board, ignoring case; at most 40 characters.",
                },
                "column_id": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "A column of the integration's board (get_board).",
                },
                "title_template": {
                    "type": "string",
                    "description": "The new task's title. " + TEMPLATE_HELP,
                },
                "description_template": {
                    "type": "string",
                    "description": "The new task's description; may be empty.",
                },
                "group_by_template": {
                    "type": "string",
                    "description": (
                        "Same value: comment on the open task instead. Empty: always new."
                    ),
                },
                "assignee_agent_id": {
                    "type": ["integer", "null"],
                    "minimum": 1,
                    "description": "Agent of the board assigned to new tasks; null for nobody.",
                },
                "on_grouped_done": {
                    "type": "string",
                    "enum": [choice.value for choice in GroupedDone],
                    "description": "Group's task done: reopen moves it back; new starts another.",
                },
                "action_path": {
                    "type": "string",
                    "description": "Generic JSON only: payload path the rules match, e.g. event.",
                },
                "action_rules": {
                    "type": "object",
                    "description": "Sentry, GitHub Issues, or generic JSON with action_path; at "
                    f"most {MAX_ACTION_RULES}, replacing all: action value to action, e.g. "
                    '{"opened": "create", "closed": "close"}. comment, close (to close_column) '
                    "and reopen act on the group's task; move_to moves it forward only (needs "
                    "group_by_template; creates it there if none); no rule: ignore. Actions: "
                    + ", ".join(action.value for action in Action if action is not Action.MOVE)
                    + ', {"move_to": <column_id>}.',
                },
                "close_column_id": {
                    "type": ["integer", "null"],
                    "minimum": 1,
                    "description": "Where close moves the task (not column_id); null: last column.",
                },
                "form": FORM_PROPERTY,
                "email": EMAIL_PROPERTY,
                "event_id": EVENT_ID_PROPERTY,
            },
            "required": ["integration_id", "event_id"],
            "additionalProperties": False,
        }
    ),
    handler=_update,
)

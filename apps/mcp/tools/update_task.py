from apps.agents.domain.actors import Actor
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, ToolError, WriteTool, with_as_agent
from apps.mcp.tools.field_json import VALUES_PROPERTY, task_fields
from apps.mcp.tools.ports import domain_errors_as_tool_errors, task_json
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import update_task

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_id": {"type": "integer", "minimum": 1},
        "title": {"type": "string", "description": "One line; inner whitespace collapses."},
        "description": {
            "type": "string",
            "description": "Plain text, line breaks kept. An empty string clears it.",
        },
        "fields": VALUES_PROPERTY,
    },
    "required": ["task_id"],
    "additionalProperties": False,
}


def _edit(arguments: JSONObject) -> TaskEdit:
    # The schema subset has no anyOf, so "at least one" is checked here, at
    # the edge, like assign_task's "exactly one".
    edit = TaskEdit(
        title=arguments.get("title"),
        description=arguments.get("description"),
        fields=arguments.get("fields"),
    )
    if edit.title is None and edit.description is None and edit.fields is None:
        raise ToolError("Give a title, a description or fields.")
    return edit


def _update(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    edit = _edit(arguments)
    with domain_errors_as_tool_errors((TaskError,)):
        task = update_task.execute(
            agent.workspace_id, arguments["task_id"], edit, actor=Actor.agent(agent.id)
        )
    # Only a call that sends fields gets them back, as create_task does.
    if edit.fields is None:
        return {"task": task_json(task)}
    return {"task": {**task_json(task), "fields": task_fields(agent.workspace_id, task)}}


TOOL = WriteTool(
    name="update_task",
    description="Edit a task's title, description or card field values; omitted ones stay.",
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_update,
)

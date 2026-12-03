from apps.agents.domain.actors import Actor
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import domain_errors_as_tool_errors, task_json
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import unarchive_task


def _unarchive_task(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    with domain_errors_as_tool_errors((TaskError,)):
        task, cascaded = unarchive_task.execute(
            agent.workspace_id, arguments["task_id"], actor=Actor.agent(agent.id)
        )
    return {"task": task_json(task), "cascaded_task_ids": list(cascaded)}


TOOL = WriteTool(
    name="unarchive_task",
    description=(
        "Restore an archived task to the bottom of its column, with the subtasks archived "
        "with it (cascaded_task_ids)."
    ),
    input_schema=with_as_agent(
        {
            "type": "object",
            "properties": {"task_id": {"type": "integer", "minimum": 1}},
            "required": ["task_id"],
            "additionalProperties": False,
        }
    ),
    handler=_unarchive_task,
)

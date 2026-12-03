from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, ToolError, WriteTool, with_as_agent
from apps.mcp.tools.ports import (
    BATCH_COMMENT_PROPERTY,
    COLUMN_NAME_PROPERTY,
    TASK_IDS_PROPERTY,
    batch_task_json,
    column_argument,
    domain_errors_as_tool_errors,
)
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import move_tasks

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_ids": TASK_IDS_PROPERTY,
        "column_id": {
            "type": "integer",
            "minimum": 1,
            "description": "A column of your board. Give it or column_name.",
        },
        "column_name": COLUMN_NAME_PROPERTY,
        "position": {
            "type": "integer",
            "minimum": 0,
            "description": "Where the first task enters (0 is the top); omit for the bottom.",
        },
        "comment": BATCH_COMMENT_PROPERTY,
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_ids", "event_id"],
    "additionalProperties": False,
}


def _move_tasks(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # A person drags card by card; one id here is that drag (K203.1).
    column = column_argument(arguments)
    if column is None:
        raise ToolError("Give exactly one of column_id or column_name.")
    with domain_errors_as_tool_errors((TaskError, BoardError, AgentError)):
        tasks, result = move_tasks.execute(
            agent.workspace_id,
            arguments["task_ids"],
            column,
            arguments.get("position"),
            arguments.get("comment"),
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {
        "tasks": [
            {
                **batch_task_json(task, result),
                "column": {"id": task.column.id, "name": task.column.name},
            }
            for task in tasks
        ]
    }


TOOL = WriteTool(
    name="move_tasks",
    description=(
        "Move 1 to 50 tasks of your board to one column, all or nothing, in list order, "
        "the optional comment posted first. Each move needs a new event_id: a reused one "
        "replays and moves nothing."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_move_tasks,
)

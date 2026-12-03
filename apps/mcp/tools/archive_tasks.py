from apps.agents.domain.actors import Actor
from apps.agents.domain.events import agent_event
from apps.agents.domain.exceptions import AgentError
from apps.mcp.agent import AuthenticatedAgent
from apps.mcp.tools.base import EVENT_ID_PROPERTY, JSONObject, WriteTool, with_as_agent
from apps.mcp.tools.ports import (
    BATCH_COMMENT_PROPERTY,
    TASK_IDS_PROPERTY,
    batch_task_json,
    domain_errors_as_tool_errors,
)
from apps.tasks.domain.exceptions import TaskError
from apps.tasks.usecases import archive_tasks

INPUT_SCHEMA: JSONObject = {
    "type": "object",
    "properties": {
        "task_ids": TASK_IDS_PROPERTY,
        "comment": BATCH_COMMENT_PROPERTY,
        "event_id": EVENT_ID_PROPERTY,
    },
    "required": ["task_ids", "event_id"],
    "additionalProperties": False,
}


def _archive_tasks(agent: AuthenticatedAgent, arguments: JSONObject) -> JSONObject:
    # A person archives card by card; one id here is that click (K203.1).
    with domain_errors_as_tool_errors((TaskError, AgentError)):
        tasks, result = archive_tasks.execute(
            agent.workspace_id,
            arguments["task_ids"],
            arguments.get("comment"),
            actor=Actor.agent(agent.id),
            event=agent_event(agent.id, arguments["event_id"]),
        )
    return {
        "tasks": [batch_task_json(task, result) for task in tasks],
        "cascaded_task_ids": list(result.cascaded_task_ids),
    }


TOOL = WriteTool(
    name="archive_tasks",
    description=(
        "Archive 1 to 50 tasks of your board, all or nothing, the optional comment posted "
        "first; a parent takes its subtasks. Each call needs a new event_id: a reused one "
        "replays and archives nothing."
    ),
    input_schema=with_as_agent(INPUT_SCHEMA),
    handler=_archive_tasks,
)

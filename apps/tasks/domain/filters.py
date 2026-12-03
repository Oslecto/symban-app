"""What list_tasks narrows a board down to for an agent (K176)."""

from dataclasses import dataclass

from apps.tasks.domain.statuses import AgentStatus


@dataclass(frozen=True)
class TaskFilter:
    """Filters ANDed with each other and with the column, tag and
    top-level ones; None leaves one off. `agent_status` is the status of
    `assignee_agent_id` on the task when both are given, otherwise of any
    agent on it. `waiting` and `stalled` filter both ways: False keeps the
    tasks without an open approval request, or not stalled.
    `assignee_person_id` keeps the tasks of that person (K203.4). `q` keeps
    the tasks with that text in the title, any case, or in the description
    too with `q_in_description`."""

    assignee_agent_id: int | None = None
    agent_status: AgentStatus | None = None
    waiting: bool | None = None
    stalled: bool | None = None
    assignee_person_id: int | None = None
    q: str | None = None
    q_in_description: bool = False


NO_FILTER = TaskFilter()

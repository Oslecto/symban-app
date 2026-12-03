"""Test helper (K176): one board with a task for each list_tasks filter."""

from dataclasses import dataclass
from datetime import timedelta

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import new_board
from apps.tasks._stalled_helpers import quiet_for
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import assign_task, create_task, request_approval, set_agent_status
from apps.workspaces.factories import MembershipFactory, a_person


@dataclass(frozen=True)
class FilterBoard:
    workspace_id: int
    board_id: int
    column_ids: list[int]
    dev: int  # agent ids
    reviewer: int
    stalled: int  # task ids, in id order
    working: int
    stopped: int
    waiting: int
    unassigned: int
    person: int  # the person on `unassigned`


def _task(workspace_id: int, column_id: int, title: str) -> int:
    return create_task.execute(workspace_id, column_id, TaskData(title=title), actor=a_person()).id


def _assign(workspace_id: int, task_id: int, agent_id: int, status: AgentStatus) -> None:
    actor = Actor.agent(agent_id)
    assign_task.execute(workspace_id, task_id, actor, actor=actor)
    if status is not AgentStatus.NONE:
        set_agent_status.execute(actor, task_id, status)


def filter_board() -> FilterBoard:
    """Dev works on `stalled` (quiet for 31 min) and `working`, stopped on
    `stopped`, where Reviewer works; Reviewer, at "none", asks on `waiting`;
    a person, at "none" too, holds `unassigned`, which has no agent."""
    workspace_id, board_id, columns = new_board()
    todo = columns[0]
    dev = AgentFactory.create(workspace_id=workspace_id, board_id=board_id, name="Dev").id
    reviewer = AgentFactory.create(workspace_id=workspace_id, board_id=board_id, name="Reviewer").id
    stalled, working, stopped, waiting, unassigned = (
        _task(workspace_id, todo, title)
        for title in ("Stalled", "Working", "Stopped", "Waiting", "Unassigned")
    )
    _assign(workspace_id, stalled, dev, AgentStatus.WORKING)
    _assign(workspace_id, working, dev, AgentStatus.WORKING)
    _assign(workspace_id, stopped, dev, AgentStatus.STOPPED)
    _assign(workspace_id, stopped, reviewer, AgentStatus.WORKING)
    _assign(workspace_id, waiting, reviewer, AgentStatus.NONE)
    request_approval.execute(
        Actor.agent(reviewer), workspace_id, waiting, "Ship it?", None, "k176-waiting"
    )
    person = Actor.person(MembershipFactory.create(workspace_id=workspace_id).user_id)
    assign_task.execute(workspace_id, unassigned, person, actor=person)
    quiet_for(stalled, timedelta(minutes=31))
    return FilterBoard(
        workspace_id,
        board_id,
        columns,
        dev,
        reviewer,
        stalled,
        working,
        stopped,
        waiting,
        unassigned,
        person.id,
    )


def more_stalled(board: FilterBoard, count: int) -> list[int]:
    """`count` more tasks like `stalled`, so a query count can grow the board."""
    ids = [_task(board.workspace_id, board.column_ids[0], "Stalled") for _ in range(count)]
    for task_id in ids:
        _assign(board.workspace_id, task_id, board.dev, AgentStatus.WORKING)
        quiet_for(task_id, timedelta(minutes=31))
    return ids

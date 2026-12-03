from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import AgentArchived
from apps.agents.gateways import agent_gateway
from apps.agents.usecases import check_acting_board
from apps.analytics.domain.card_writes import CardAction
from apps.analytics.usecases import record_card_written
from apps.boards.gateways import board_access_gateway, board_gateway
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import trigger_agents
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.exceptions import (
    AssigneeHasNoAccess,
    AssigneeNotInWorkspace,
    AssigneeOnAnotherBoard,
    IntegrationNotAssignable,
    ReplaceNeedsAgent,
    TaskNotFound,
)
from apps.tasks.gateways import activity_gateway, assignee_gateway, task_gateway
from apps.tasks.usecases import unassign_task
from apps.tasks.usecases._assignees import assignee_payload
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._timeline import activity_entry
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


def _belongs_to(workspace_id: int, assignee: Actor) -> bool:
    if assignee.is_agent:
        return agent_gateway.is_in_workspace(workspace_id, assignee.id)
    return membership_gateway.is_member(workspace_id, assignee.id)


def _check_new_agent(workspace_id: int, task_board_id: int, agent_id: int) -> None:
    """Raises AgentArchived for an archived agent (K109), and
    AssigneeOnAnotherBoard when the agent belongs to another board than the
    task's (K57.3). The agent row is locked until the transaction ends, as
    archive_agent locks it: an assignment never lands on an agent archived
    meanwhile, nor slips past its release."""
    agent = agent_gateway.lock_agent(workspace_id, agent_id)
    assert agent is not None  # _belongs_to checked it, in this transaction.
    if agent.archived_at is not None:
        raise AgentArchived(agent_id)
    if agent.board_id != task_board_id:
        task_board = board_gateway.get_board(workspace_id, task_board_id)
        raise AssigneeOnAnotherBoard(agent_id, agent.board.name, task_board.name, task_board.id)


def _check_new(workspace_id: int, task_board_id: int, assignee: Actor) -> None:
    """A new agent must be of the task's board; a new person must open it
    (K395: a private board's task is only for its members and owners)."""
    if assignee.is_agent:
        _check_new_agent(workspace_id, task_board_id, assignee.id)
    elif not board_access_gateway.can_access(workspace_id, task_board_id, assignee.id):
        raise AssigneeHasNoAccess(assignee.id)


@user_action("assign_task")
def execute(
    workspace_id: int, task_id: int, assignee: Actor, *, actor: Actor, replace: bool = False
) -> None:
    """Assign a person or an agent of the workspace to a task.

    Idempotent: assigning someone already assigned changes nothing, and an
    agent keeps its status. A new agent assignment starts at "none" and
    dispatches `task.assigned` to that agent (#27), unless `actor` is that
    agent; assigning again dispatches nothing. A new person assignment
    goes as `task.assigned` to the workspace webhook only, when it is on
    (K31.5.2). Only a new assignment writes
    the "assigned" timeline entry (#9), naming the assignee as it is now.

    An agent must belong to the task's board (K57.3). An agent of another
    board assigned before agents had boards stays, and assigning it again
    still changes nothing.

    An archived agent (K109) cannot be newly assigned; one already on the
    task (a done task keeps it) changes nothing, as above.

    An integration only acts (ADR-002, K134.2): it is never assigned.

    With `replace` (K220), the task's other agents leave it once the agent
    is assigned, in the same transaction; people stay.

    A person must open the task's board (K395): AssigneeHasNoAccess
    otherwise. One already on the task stays.

    Raises TaskNotFound, AssigneeNotInWorkspace, AgentArchived,
    AssigneeOnAnotherBoard, AssigneeHasNoAccess, IntegrationNotAssignable or ReplaceNeedsAgent
    (replace with a person).
    """
    if assignee.is_integration:
        raise IntegrationNotAssignable()
    if replace and not assignee.is_agent:
        raise ReplaceNeedsAgent()
    with transaction.atomic():
        _assign(workspace_id, task_id, assignee, actor)
        if replace:
            _drop_other_agents(workspace_id, task_id, assignee.id, actor)


def _drop_other_agents(workspace_id: int, task_id: int, keep_agent_id: int, actor: Actor) -> None:
    """Mirrors the final state (K220): the assigned agent is the task's only
    agent. Each removal is an unassign, so its timeline entry, cleared status
    and workspace-only `task.unassigned` come with it."""
    for agent_id in assignee_gateway.agent_ids(task_id):
        if agent_id != keep_agent_id:
            unassign_task.execute(workspace_id, task_id, Actor.agent(agent_id), actor=actor)


def _assign(workspace_id: int, task_id: int, assignee: Actor, actor: Actor) -> None:
    task = task_gateway.find_task(workspace_id, task_id)
    if task is None:
        raise TaskNotFound()
    check_acting_board.execute(actor, task.column.board_id)
    if not _belongs_to(workspace_id, assignee):
        raise AssigneeNotInWorkspace()
    # Already on the task (even from another board, before K57.3, or a
    # person since kept off a private board): add_assignee below changes
    # nothing, so no board check.
    if assignee_gateway.find_assignee(task_id, assignee) is None:
        _check_new(workspace_id, task.column.board_id, assignee)
    if not assignee_gateway.add_assignee(task_id, assignee):
        return
    row = assignee_gateway.find_assignee(task_id, assignee)
    assert row is not None  # Just added, in this transaction.
    assigned = activity_gateway.record(
        task_id, ActivityKind.ASSIGNED, actor, payload=assignee_payload(row)
    )
    record_card_written.execute(
        workspace_id, task.column.board_id, task_id, CardAction.ASSIGN, actor
    )
    # A person is woken by nobody, but the workspace's manager still
    # hears of the assignment (K31.5.2): no agent to wake, same event.
    trigger_agents.execute(
        actor,
        DispatchEvent.TASK_ASSIGNED,
        task_id,
        [assignee.id] if assignee.is_agent else [],
        activity=activity_entry(assigned),
    )
    task_changed(task_id)

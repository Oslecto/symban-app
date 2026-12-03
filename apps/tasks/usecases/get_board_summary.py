from collections import Counter

from django.utils import timezone

from apps.boards.gateways import board_gateway, column_gateway
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.board_summaries import (
    AttentionAgent,
    AttentionCard,
    BlockedCard,
    BoardSummary,
    ColumnCount,
    attention,
    capped,
)
from apps.tasks.domain.dependencies import waiting_keys
from apps.tasks.domain.stalled import is_stalled
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.domain.unattended import (
    CardWatch,
    Wait,
    late,
    next_change,
    unattended,
    waiting_since,
)
from apps.tasks.gateways import activity_gateway, assignee_gateway, task_gateway
from apps.tasks.usecases import get_board_version
from apps.tasks.usecases._assignees import assignee_via
from apps.tasks.usecases._dependencies import board_dependencies
from core.user_action import user_action


def _agents_by_task(board_id: int) -> dict[int, tuple[AttentionAgent, ...]]:
    agents: dict[int, list[AttentionAgent]] = {}
    for assignee in assignee_gateway.list_for_board(board_id):
        if assignee.agent is not None:
            agents.setdefault(assignee.task_id, []).append(
                AttentionAgent(
                    assignee.agent.pk,
                    assignee.agent.name,
                    AgentStatus(assignee.agent_status),
                    assignee_via(assignee),
                )
            )
    return {task_id: tuple(task_agents) for task_id, task_agents in agents.items()}


@user_action("get_board_summary")
def execute(workspace_id: int, board_id: int) -> BoardSummary:
    """The board in a few lines (K179): each column's count of cards on
    the board, the cards that need attention (an agent working, in error
    or stalled, or an open approval request), the cards blocked by a
    dependency not done yet with the keys they wait on (K212.3), when an agent last wrote on
    it and whether nobody attends it, apart from the cards that waited
    for an agent's reply over 2 h (K346, domain/unattended.py), plus the
    version and cursor of get_board_version, so a routine can keep them
    and next time poll only that. A constant number of queries, whatever
    the size of the board. Read-only, so it takes no actor.

    Raises BoardNotFound, also for a board of another workspace.
    """
    version = get_board_version.execute(workspace_id, board_id)
    board = board_gateway.get_board(workspace_id, board_id)
    columns = column_gateway.list_columns(board.pk)
    agents = _agents_by_task(board.pk)
    dependencies = board_dependencies(board.pk, columns[-1].pk)
    now = timezone.now()
    cards: list[AttentionCard] = []
    blocked_cards: list[BlockedCard] = []
    waits: list[Wait] = []
    rows = task_gateway.board_watch(board.pk)
    for task_id, key, title, column_id, last_at, actor, kind, waiting in rows:
        task_agents = agents.get(task_id, ())
        stalled = is_stalled((agent.status for agent in task_agents), last_at, now)
        cards.append(AttentionCard(task_id, key, title, column_id, task_agents, stalled, waiting))
        waiting_on = waiting_keys(dependencies.get(task_id, ()))
        if waiting_on:
            blocked_cards.append(BlockedCard(task_id, key, column_id, waiting_on))
        since = waiting_since(
            CardWatch(
                task_id=task_id,
                has_agent=bool(task_agents),
                in_last_column=column_id == columns[-1].pk,
                has_open_approval=waiting,
                stalled=stalled,
                last_activity_at=last_at,
                newest_actor=actor,
                newest_kind=None if kind is None else ActivityKind(kind),
            )
        )
        if since is not None:
            waits.append(Wait(task_id, key, since))
    counts = Counter(card.column_id for card in cards)
    shown, more = attention(cards)
    blocked_shown, blocked_more = capped(blocked_cards)
    late_shown, late_more = capped(late(now, waits))
    last_agent_at = activity_gateway.last_agent_activity_at(board.pk)
    return BoardSummary(
        board_id=board.pk,
        board_name=board.name,
        version=version.version,
        cursor=version.cursor,
        columns=tuple(ColumnCount(c.pk, c.name, counts[c.pk]) for c in columns),
        attention=shown,
        attention_more=more,
        last_agent_activity_at=last_agent_at,
        unattended=unattended(now, last_agent_at, board.created_at),
        changes_at=next_change(now, waits, last_agent_at),
        blocked=blocked_shown,
        blocked_more=blocked_more,
        waiting_for_agent=late_shown,
        waiting_for_agent_more=late_more,
    )

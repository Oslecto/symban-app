from collections.abc import Collection, Iterable

from django.db.models import Count, Q
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.tasks.domain.answered import AnsweredKey
from apps.tasks.domain.approvals import Answer, ApprovalState
from apps.tasks.models import ApprovalRequest

# Who asked and who answered, for reads that show them (K67), and who was
# asked with the board it is on (K413: whether they still open it).
_WHO = ("agent", "answered_by_person", "answered_by_agent", "recipient", "task__column")


def supersede_open(task_id: int) -> int | None:
    """Close the task's open request, if any, as superseded, and return its
    id; None when there was none. Call with the task locked, before opening
    the next one.
    """
    open_request = ApprovalRequest.objects.filter(task_id=task_id, state="open")
    request_id = open_request.values_list("pk", flat=True).first()
    open_request.update(state="superseded")
    return request_id


def open_counts_by_agent(agent_ids: list[int]) -> dict[int, int]:
    """How many open requests each agent asked, by agent id; an agent with
    none is left out. One query (K109.3: the Archive confirmation)."""
    rows = (
        ApprovalRequest.objects.filter(agent_id__in=agent_ids, state="open")
        .values("agent_id")
        .annotate(count=Count("pk"))
        .values_list("agent_id", "count")
    )
    return dict(rows)


def withdraw_open_of_agent(agent_id: int) -> list[ApprovalRequest]:
    """Close every open request the agent asked as withdrawn (K109) and
    return them, oldest first, with the agent loaded. The rows are locked
    first, so one answered meanwhile is left as it is."""
    requests = list(
        ApprovalRequest.objects.filter(agent_id=agent_id, state="open")
        .select_related("agent")
        .select_for_update(of=("self",))
        .order_by("created_at", "pk")
    )
    ApprovalRequest.objects.filter(pk__in=[r.pk for r in requests]).update(state="withdrawn")
    return requests


def create_request(
    task_id: int,
    agent_id: int,
    question: str,
    action_label: str,
    options: tuple[str, ...] = (),
    multiple: bool = False,
    *,
    recipient_id: int | None = None,
) -> ApprovalRequest:
    return ApprovalRequest.objects.create(
        task_id=task_id,
        agent_id=agent_id,
        question=question,
        action_label=action_label,
        options=list(options),
        multiple=multiple,
        recipient_id=recipient_id,
    )


def get_request(request_id: int) -> ApprovalRequest:
    # With its task: the approval tools answer with the task's key (K203.2).
    return ApprovalRequest.objects.select_related("task").get(pk=request_id)


def find_request(workspace_id: int, request_id: int) -> ApprovalRequest | None:
    """The request, or None when its task is not on a board of that
    workspace."""
    return (
        ApprovalRequest.objects.filter(
            task__column__board__workspace_id=workspace_id, pk=request_id
        )
        .select_related(*_WHO, "task")
        .first()
    )


def open_for_board(board_id: int) -> list[ApprovalRequest]:
    """The open request of each task of the board that has one, with the
    agent loaded (one query). At most one per task (constraint)."""
    return list(
        ApprovalRequest.objects.filter(
            task__column__board_id=board_id, state="open"
        ).select_related("agent", "recipient", "task__column")
    )


def find_open(task_id: int) -> ApprovalRequest | None:
    """The task's open request with the agent loaded, or None."""
    return (
        ApprovalRequest.objects.filter(task_id=task_id, state="open")
        .select_related("agent", "recipient", "task__column")
        .first()
    )


def answer_open(
    request_id: int, answer: Answer, answerer: Actor, choices: tuple[str, ...] = ()
) -> bool:
    """Close the request with the answer, and the chosen option keys, if it
    is still open (compare and set). False when it was not open: already
    answered or superseded.
    """
    field = "answered_by_agent_id" if answerer.is_agent else "answered_by_person_id"
    updated = ApprovalRequest.objects.filter(pk=request_id, state="open").update(
        state=answer.state.value,
        answer=answer.text,
        choices=list(choices),
        answered_at=timezone.now(),
        **{field: answerer.id},
    )
    return updated == 1


def open_in_workspace(
    workspace_id: int,
    board_id: int | None = None,
    agent_id: int | None = None,
    *,
    within: Collection[int] | None = None,
) -> list[ApprovalRequest]:
    """Every open request of the workspace (or of one of its boards, or
    asked by one agent) on a task that is not archived (#20: an archived
    task is off the board, so it waits on nobody), on a board that is not
    archived either (K157.4: it is back when the board is), with the task,
    board and agent loaded (one query), oldest first."""
    requests = ApprovalRequest.objects.filter(
        task__column__board__workspace_id=workspace_id,
        task__column__board__archived_at__isnull=True,
        task__archived_at__isnull=True,
        state="open",
    )
    if board_id is not None:
        requests = requests.filter(task__column__board_id=board_id)
    if agent_id is not None:
        requests = requests.filter(agent_id=agent_id)
    if within is not None:
        requests = requests.filter(task__column__board_id__in=within)
    return list(
        requests.select_related("task__column__board", "agent", "recipient").order_by(
            "created_at", "pk"
        )
    )


def answered_in_workspace(
    workspace_id: int,
    board_id: int | None,
    agent_id: int | None,
    after: AnsweredKey,
    limit: int,
    *,
    within: Collection[int] | None = None,
) -> list[ApprovalRequest]:
    """Up to `limit` approved or replied requests of the workspace (or of
    one of its boards, or asked by one agent) whose (answered_at, id) comes
    after `after`, in that order, archived tasks included, with the task,
    board, agent and whoever answered loaded (one query; K67)."""
    requests = ApprovalRequest.objects.filter(
        Q(answered_at__gt=after.answered_at) | Q(answered_at=after.answered_at, pk__gt=after.id),
        task__column__board__workspace_id=workspace_id,
        state__in=(ApprovalState.APPROVED.value, ApprovalState.REPLIED.value),
    )
    if board_id is not None:
        requests = requests.filter(task__column__board_id=board_id)
    if agent_id is not None:
        requests = requests.filter(agent_id=agent_id)
    if within is not None:
        requests = requests.filter(task__column__board_id__in=within)
    return list(
        requests.select_related(*_WHO, "task__column__board").order_by("answered_at", "pk")[:limit]
    )


def open_ids(workspace_id: int) -> list[int]:
    """Ids of the workspace's open requests, in id order: what the
    'Waiting on you' counter depends on (K38), in one light query. Not
    those of an archived board, which the counter leaves out (K157.4)."""
    return list(
        ApprovalRequest.objects.filter(
            task__column__board__workspace_id=workspace_id,
            task__column__board__archived_at__isnull=True,
            state="open",
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def waiting_task_ids(task_ids: Iterable[int]) -> set[int]:
    """Which of these tasks have an open approval request."""
    return set(
        ApprovalRequest.objects.filter(task_id__in=list(task_ids), state="open").values_list(
            "task_id", flat=True
        )
    )


def open_counts_by_board(board_ids: Collection[int]) -> dict[int, int]:
    """How many open requests wait on a person, by board, on its cards not
    archived; a board with none is left out. One query (K400)."""
    rows = (
        ApprovalRequest.objects.filter(
            task__board_id__in=board_ids, task__archived_at__isnull=True, state="open"
        )
        .values("task__board_id")
        .annotate(count=Count("pk"))
        .values_list("task__board_id", "count")
    )
    return dict(rows)

from collections.abc import Collection
from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.db.models import Count, Max, Q

from apps.agents.domain.actors import Actor, ActorKind
from apps.agents.domain.credentials import credential_provenance
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.board_versions import TimelineSummary
from apps.tasks.domain.column_times import COLUMN_EVENT_KINDS, ColumnEvent
from apps.tasks.domain.work_reports import Entry
from apps.tasks.models import Activity, TaskAssignee
from core import request_credential

if TYPE_CHECKING:
    from django.db.models import QuerySet


# The FK each actor kind fills (Activity's activity_actor_matches_kind).
_ACTOR_FK = {
    ActorKind.PERSON: "actor_person_id",
    ActorKind.AGENT: "actor_agent_id",
    ActorKind.INTEGRATION: "actor_integration_id",
}


def _actor_fields(actor: Actor | None) -> dict[str, Any]:
    if actor is None:
        return {"actor_kind": "system"}
    return {"actor_kind": actor.kind.value, _ACTOR_FK[actor.kind]: actor.id}


def record(
    task_id: int,
    kind: ActivityKind,
    actor: Actor | None,
    *,
    text: str = "",
    # Any: JSON values; each kind's keys are listed in domain/activity.py.
    payload: dict[str, Any] | None = None,
) -> Activity:
    """Write one timeline entry; `actor` None is the system. Call it inside
    the use case's transaction, after the change, so a failure rolls both
    back. The one helper every task-changing use case shares (#9).

    During an MCP call, an agent's entry also names the credential used
    (`source`, `credential`; domain/credentials.py), never its secret."""
    provenance = credential_provenance(request_credential.current(), actor)
    return Activity.objects.create(
        task_id=task_id,
        kind=kind.value,
        text=text,
        payload={**(payload or {}), **provenance},
        **_actor_fields(actor),
    )


def _with_actors() -> "QuerySet[Activity]":
    # K219.4: the person's membership comes along, for their photo.
    return Activity.objects.select_related(
        "actor_person__membership", "actor_agent", "actor_integration"
    )


def get(activity_id: int) -> Activity:
    """The entry with its person, agent or integration loaded."""
    return _with_actors().get(pk=activity_id)


def list_newest(task_id: int, limit: int) -> list[Activity]:
    """The task's newest `limit` entries with their author loaded
    (one query), oldest first, as the timeline reads."""
    newest = _with_actors().filter(task_id=task_id).order_by("-created_at", "-id")[:limit]
    return list(reversed(newest))


def board_summary(board_id: int) -> TimelineSummary:
    """The timeline of the board's tasks in counts and newest ids, all
    entries and those by someone other than an agent, a person or an
    integration, alone (K38, K291), in one query."""
    attention = Q(actor_kind__in=(ActorKind.PERSON.value, ActorKind.INTEGRATION.value))
    summary = Activity.objects.filter(task__column__board_id=board_id).aggregate(
        count=Count("pk"),
        newest=Max("pk"),
        attention_count=Count("pk", filter=attention),
        attention_newest=Max("pk", filter=attention),
    )
    return TimelineSummary(
        entries=summary["count"],
        newest=summary["newest"] or 0,
        attention_entries=summary["attention_count"],
        attention_newest=summary["attention_newest"] or 0,
    )


def last_activity_at(task_id: int) -> datetime | None:
    """When the task's newest timeline entry was written; None with none (K70)."""
    newest: datetime | None = Activity.objects.filter(task_id=task_id).aggregate(
        newest=Max("created_at")
    )["newest"]
    return newest


def newest_entry(task_id: int) -> tuple[datetime, str, str] | None:
    """(time, actor kind, kind) of the task's newest timeline entry; None
    with none (K346)."""
    return (
        Activity.objects.filter(task_id=task_id)
        .order_by("-created_at", "-pk")
        .values_list("created_at", "actor_kind", "kind")
        .first()
    )


def last_agent_activity_at(board_id: int) -> datetime | None:
    """When an agent last wrote on the timeline of a task of the board,
    archived tasks included; None if no agent ever did (K179)."""
    newest: datetime | None = Activity.objects.filter(
        task__column__board_id=board_id, actor_kind=ActorKind.AGENT.value
    ).aggregate(newest=Max("created_at"))["newest"]
    return newest


def first_agent_entry(workspace_id: int, *, board_id: int | None = None) -> Activity | None:
    """The workspace's oldest agent entry on the timeline of a card,
    archived cards included, with its task (one query); None if no agent
    ever wrote (K320: the setup banner shows until then). With `board_id`,
    the oldest on that board's cards (K320.3: the onboarding links to it)."""
    entries = Activity.objects.filter(
        task__board__workspace_id=workspace_id, actor_kind=ActorKind.AGENT.value
    )
    if board_id is not None:
        entries = entries.filter(task__board_id=board_id)
    return entries.select_related("task").order_by("pk").first()


def count_after(board_id: int, after_id: int, exclude: Actor | None) -> int:
    """Entries of the board's tasks with an id above `after_id`, leaving
    out those `exclude` wrote (K38: what others changed since a look)."""
    entries = Activity.objects.filter(task__column__board_id=board_id, pk__gt=after_id)
    if exclude is not None:
        entries = entries.exclude(**_actor_fields(exclude))
    return entries.count()


def list_after(
    board_id: int, after_id: int, limit: int, exclude: Actor | None = None
) -> list[Activity]:
    """Up to `limit` entries of the board's tasks with an id above
    `after_id`, in id order, each with its task, the task's column and its
    author loaded (one query; K66). Without those `exclude`
    wrote, when given (K39: what others changed)."""
    entries = (
        _with_actors()
        .select_related("task__column")
        .filter(task__column__board_id=board_id, pk__gt=after_id)
        .order_by("pk")
    )
    if exclude is not None:
        entries = entries.exclude(**_actor_fields(exclude))
    return list(entries[:limit])


def newest_id_until(workspace_id: int, until: datetime) -> int:
    """The id of the workspace's newest timeline entry written at `until`
    or before (0 with none): where an agent's inbox starts (K165)."""
    newest: int | None = Activity.objects.filter(
        task__board__workspace_id=workspace_id, created_at__lte=until
    ).aggregate(newest=Max("pk"))["newest"]
    return newest or 0


def list_for_agents(board_id: int, after_id: int, limit: int) -> list[Activity]:
    """Every agent's inbox on one board (K350, domain/inbox.py): up to
    `limit` entries of the board's tasks with an id above `after_id`, in id
    order, that may concern some agent: answers to requests, comments on
    tasks an agent is assigned to (now), agents' assignments and mentions
    of agents. Their authors too: which agents an entry concerns, author
    left out, is domain/inbox.interested_agents's to say. Each with its
    task, the task's column and its author loaded (one query)."""
    assigned_to_an_agent = TaskAssignee.objects.filter(agent__isnull=False).values("task_id")
    mention = [{"kind": "agent"}]
    concerns_an_agent = (
        Q(kind__in=[ActivityKind.APPROVED, ActivityKind.REPLIED])
        | Q(kind=ActivityKind.COMMENT, task_id__in=assigned_to_an_agent)
        | Q(kind=ActivityKind.ASSIGNED, payload__assignee__kind="agent")
        | Q(payload__mentions__contains=mention)
        | Q(payload__mentions_added__contains=mention)
    )
    entries = (
        _with_actors()
        .select_related("task__column")
        .filter(concerns_an_agent, task__board_id=board_id, pk__gt=after_id)
        .order_by("pk")
    )
    return list(entries[:limit])


def list_for_agent(
    workspace_id: int, agent_id: int, after_id: int, limit: int, board_id: int | None = None
) -> list[Activity]:
    """An agent's inbox (K165, domain/inbox.py): up to `limit` entries of
    the workspace's tasks (of the board's only, with `board_id`, K350) with
    an id above `after_id`, in id order, that others wrote: answers to
    requests the agent asked, comments on tasks it is assigned to (now),
    its own assignments and mentions of it (K115: a comment's, or those a
    created or edited description added). Each with its task, the task's
    column and its author loaded (one query)."""
    assigned_to_agent = TaskAssignee.objects.filter(agent_id=agent_id).values("task_id")
    mention = [{"kind": "agent", "id": agent_id}]
    concerns_agent = (
        Q(
            kind__in=[ActivityKind.APPROVED, ActivityKind.REPLIED],
            payload__agent__id=agent_id,
        )
        | Q(kind=ActivityKind.COMMENT, task_id__in=assigned_to_agent)
        | Q(
            kind=ActivityKind.ASSIGNED,
            payload__assignee__kind="agent",
            payload__assignee__id=agent_id,
        )
        | Q(payload__mentions__contains=mention)
        | Q(payload__mentions_added__contains=mention)
    )
    entries = (
        _with_actors()
        .select_related("task__column")
        .filter(concerns_agent, task__board__workspace_id=workspace_id, pk__gt=after_id)
        .exclude(**_actor_fields(Actor.agent(agent_id)))
        .order_by("pk")
    )
    if board_id is not None:
        entries = entries.filter(task__board_id=board_id)
    return list(entries[:limit])


def _mentioning_person(
    workspace_id: int, person_id: int, within: Collection[int] | None = None
) -> "QuerySet[Activity]":
    """The workspace's timeline entries that mention the person (K115: a
    comment's, or those a created or edited description added), without
    the ones the person wrote; only on the boards `within` when given."""
    mention = [{"kind": "person", "id": person_id}]
    entries = Activity.objects.filter(
        Q(payload__mentions__contains=mention) | Q(payload__mentions_added__contains=mention),
        task__board__workspace_id=workspace_id,
    ).exclude(**_actor_fields(Actor.person(person_id)))
    if within is not None:
        entries = entries.filter(task__board_id__in=within)
    return entries


def list_mentioning_person(
    workspace_id: int, person_id: int, limit: int, *, within: Collection[int] | None
) -> list[Activity]:
    """A person's Mentions panel (K115.5): up to `limit` entries that
    mention them on the boards `within` (None: every board), newest first,
    each with its task and author loaded (one query)."""
    entries = (
        _mentioning_person(workspace_id, person_id, within)
        .select_related("task", "actor_person__membership", "actor_agent", "actor_integration")
        .order_by("-pk")
    )
    return list(entries[:limit])


def list_mentioning_person_on_board(
    workspace_id: int, person_id: int, board_id: int, limit: int
) -> list[Activity]:
    """The person's mentions on the tasks of one board (K241), as
    list_mentioning_person lists them."""
    entries = (
        _mentioning_person(workspace_id, person_id)
        .filter(task__board_id=board_id)
        .select_related("task", "actor_person__membership", "actor_agent", "actor_integration")
        .order_by("-pk")
    )
    return list(entries[:limit])


def count_mentioning_person(
    workspace_id: int, person_id: int, after_id: int, *, within: Collection[int] | None
) -> int:
    """How many entries mention the person with an id above `after_id`, on
    the boards `within` (None: every board)."""
    return _mentioning_person(workspace_id, person_id, within).filter(pk__gt=after_id).count()


def newest_mentioning_person(workspace_id: int, person_id: int, at_most: int) -> int | None:
    """The id of the newest entry that mentions the person with an id of
    `at_most` or below; None with none."""
    newest: int | None = (
        _mentioning_person(workspace_id, person_id)
        .filter(pk__lte=at_most)
        .aggregate(newest=Max("pk"))["newest"]
    )
    return newest


_REPORT_FIELDS = (
    "task_id",
    "task__board_id",
    "kind",
    "created_at",
    "actor_kind",
    "actor_person_id",
    "payload__credential__kind",
    "payload__credential__id",
    "payload__to_column__id",
    "payload__column__id",
)


def _report_entries(rows: "QuerySet[Activity]") -> list[Entry]:
    entries = []
    for row in rows.order_by("created_at", "pk").values_list(*_REPORT_FIELDS):
        task_id, board_id, kind, at, actor_kind, person_id, cred_kind, cred_id, to_col, col = row
        column_id = {ActivityKind.MOVED.value: to_col, ActivityKind.CREATED.value: col}.get(kind)
        entries.append(
            Entry(
                task_id=task_id,
                board_id=board_id,
                kind=kind,
                at=at,
                actor_kind=actor_kind,
                person_id=person_id,
                credential_kind=cred_kind,
                credential_id=cred_id,
                column_id=column_id,
            )
        )
    return entries


def report_entries_since(board_ids: Collection[int], since: datetime) -> list[Entry]:
    """Every timeline entry of those boards' cards, archived ones too, from
    `since` on, oldest first, as the work report reads them (K400). One query."""
    return _report_entries(
        Activity.objects.filter(task__board_id__in=board_ids, created_at__gte=since)
    )


_COLUMN_EVENT_FIELDS = (
    "task_id",
    "task__board_id",
    "task__key",
    "kind",
    "created_at",
    "payload__to_column__id",
    "payload__column__id",
    "payload__from_column__id",
)


def _column_events(rows: "QuerySet[Activity]") -> list[ColumnEvent]:
    events = []
    for row in rows.values_list(*_COLUMN_EVENT_FIELDS):
        task_id, board_id, key, kind, at, to_column, column, from_column = row
        events.append(
            ColumnEvent(
                task_id=task_id,
                board_id=board_id,
                task_key=key,
                kind=kind,
                at=at,
                column_id=to_column if kind == ActivityKind.MOVED.value else column,
                from_column_id=from_column,
            )
        )
    return events


def _column_rows(board_ids: Collection[int]) -> "QuerySet[Activity]":
    return Activity.objects.filter(task__board_id__in=board_ids, kind__in=COLUMN_EVENT_KINDS)


def column_events_since(board_ids: Collection[int], since: datetime) -> list[ColumnEvent]:
    """The column events (created, moved, archived, unarchived) of those
    boards' cards from `since` on, oldest first (K407). One query; no index
    of its own (measured in K407, comment 22816)."""
    rows = _column_rows(board_ids).filter(created_at__gte=since)
    return _column_events(rows.order_by("created_at", "pk"))


def last_column_events_before(board_ids: Collection[int], before: datetime) -> list[ColumnEvent]:
    """Each of those boards' cards' last column event before `before`: the
    entry of a passage that ends in the period or is still open (K407).
    One query (DISTINCT ON)."""
    rows = _column_rows(board_ids).filter(created_at__lt=before)
    newest_first = rows.order_by("task_id", "-created_at", "-pk").distinct("task_id")
    return _column_events(newest_first)


def report_entries_before(task_ids: Collection[int], before: datetime) -> list[Entry]:
    """The entries of those cards before `before`, oldest first: who acted
    on a delivered card before the period (K400). One query."""
    return _report_entries(Activity.objects.filter(task_id__in=task_ids, created_at__lt=before))

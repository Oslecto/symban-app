"""How long a card has waited for an agent's reply (K346), from what the
card use cases already read, for its "No agent reply for ..." badge."""

from collections.abc import Iterable
from datetime import datetime, timedelta

from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.cards import CardAssignee
from apps.tasks.domain.unattended import CardWatch, unanswered_for


def card_unanswered(
    task_id: int,
    assignees: Iterable[CardAssignee],
    newest: tuple[datetime | None, str | None, str | None],
    *,
    done: bool,
    has_request: bool,
    stalled: bool,
    now: datetime,
) -> timedelta | None:
    """`newest`: the time, actor kind and kind of the card's newest
    timeline entry, all None without one."""
    last_activity_at, actor, kind = newest
    card = CardWatch(
        task_id=task_id,
        has_agent=any(assignee.is_agent for assignee in assignees),
        in_last_column=done,
        has_open_approval=has_request,
        stalled=stalled,
        last_activity_at=last_activity_at,
        newest_actor=actor,
        newest_kind=None if kind is None else ActivityKind(kind),
    )
    return unanswered_for(card, now)

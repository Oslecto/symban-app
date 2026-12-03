""" "Group by" (K134): what a delivery does to the task its group already
has, if any."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from apps.integrations.domain.entities import GroupedDone
from apps.integrations.domain.exceptions import MoveColumnGone
from apps.integrations.domain.rules import Action

# Why a delivery was ignored: always our text (K134.4).
IGNORED_BY_RULES = "The integration's rules ignore this event."
NO_OPEN_TASK = "No open task of this group to comment on."
NO_TASK = "No task of this group yet."
ALREADY_CLOSED = "The group's task is already closed."
ALREADY_OPEN = "The group's task is already open."
TASK_ARCHIVED = "The group's task is archived."


class GroupedTask(StrEnum):
    """The group's task as a delivery finds it. An archived (or deleted)
    task counts as none: the delivery starts a new one."""

    NONE = "none"
    OPEN = "open"
    DONE = "done"  # closed: in the closing column or the board's last one


class DeliveryEffect(StrEnum):
    """What an applied delivery did; the delivery log shows it."""

    CREATED = "created"
    COMMENTED = "commented"
    REOPENED = "reopened"
    CLOSED = "closed"
    MOVED = "moved"  # K326.4: forward to a move rule's column


@dataclass(frozen=True)
class Decision:
    """What a delivery does to its group's task: an effect, or none and
    why it is ignored."""

    effect: DeliveryEffect | None
    reason: str = ""


def grouped_task(*, found: bool, archived: bool, closed: bool) -> GroupedTask:
    if not found or archived:
        return GroupedTask.NONE
    return GroupedTask.DONE if closed else GroupedTask.OPEN


def decide(action: Action, state: GroupedTask, on_grouped_done: GroupedDone) -> Decision:
    """What `action` does to the group's task, as it is in `state`. The
    actions other than create need the task (K134, Rules): without it, or
    with it already as asked, the delivery is ignored."""
    if action is Action.CREATE:
        return Decision(_created(state, on_grouped_done))
    effect = _UPDATES.get((action, state))
    if effect is not None:
        return Decision(effect)
    return Decision(None, _ignored_reason(action, state))


_UPDATES = {
    (Action.COMMENT, GroupedTask.OPEN): DeliveryEffect.COMMENTED,
    (Action.CLOSE, GroupedTask.OPEN): DeliveryEffect.CLOSED,
    (Action.REOPEN, GroupedTask.DONE): DeliveryEffect.REOPENED,
}


def _ignored_reason(action: Action, state: GroupedTask) -> str:
    if action is Action.IGNORE:
        return IGNORED_BY_RULES
    if action is Action.COMMENT:
        return NO_OPEN_TASK
    if state is GroupedTask.NONE:
        return NO_TASK
    return ALREADY_CLOSED if action is Action.CLOSE else ALREADY_OPEN


def _created(state: GroupedTask, on_grouped_done: GroupedDone) -> DeliveryEffect:
    if state is GroupedTask.OPEN:
        return DeliveryEffect.COMMENTED
    if state is GroupedTask.DONE and on_grouped_done is GroupedDone.REOPEN:
        return DeliveryEffect.REOPENED
    return DeliveryEffect.CREATED


def occurrence_comment(title: str) -> str:
    return f"New occurrence: {title}" if title else "New occurrence."


def reopened_comment(title: str) -> str:
    return f"Reopened by a new occurrence: {title}" if title else "Reopened by a new occurrence."


def event_comment(event: str, title: str) -> str:
    """The comment a provider's event leaves on the group's task: what
    happened (`resolved`, `edited`), then the delivery's title."""
    what = event.capitalize() or "Updated"
    return f"{what}: {title}" if title else f"{what}."


def decide_move(
    *,
    found: bool,
    archived: bool,
    task_column: int | None,
    target: int,
    columns: Sequence[tuple[int, str]],
) -> Decision:
    """What a move rule (K326.4) does to the group's task: move it to
    `target` only forward, by the columns' current order (`columns`, (id,
    name) left to right), so events arriving out of order and a person's
    own moves forward are never undone. Without a task it creates one in
    `target`; an archived one is the board's decision and stays. The
    "closed" of Group by does not apply. Raises MoveColumnGone."""
    order = [column_id for column_id, _ in columns]
    if target not in order:
        raise MoveColumnGone()
    if not found:
        return Decision(DeliveryEffect.CREATED)
    if archived:
        return Decision(None, TASK_ARCHIVED)
    if task_column in order and order.index(task_column) >= order.index(target):
        return Decision(None, f"Already at or past {dict(columns)[target]}.")
    return Decision(DeliveryEffect.MOVED)


def moved_comment(event: str, at: datetime) -> str:
    """The comment a move leaves: the event and when it happened, in UTC."""
    return f"{event or 'Moved'} on {at.astimezone(UTC):%Y-%m-%d %H:%M} UTC"

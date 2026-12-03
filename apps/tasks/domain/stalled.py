"""Work that looks stuck (K70): an agent says "working" on a task, but the
task's timeline has been quiet for a while. An agent that died keeps its
"working" status forever, so the board says so instead of trusting it."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from apps.tasks.domain.statuses import AgentStatus

# Fixed on purpose (K70, approval #33): 15 min flagged long tasks with no
# comment; a per-board setting was more screen and more tool than asked for.
STALLED_AFTER = timedelta(minutes=30)


def is_stalled(
    statuses: Iterable[AgentStatus], last_activity_at: datetime | None, now: datetime
) -> bool:
    """Some agent on the task is working and its timeline has been quiet for
    more than STALLED_AFTER. A task with no timeline entry is not stalled."""
    if last_activity_at is None or AgentStatus.WORKING not in set(statuses):
        return False
    return now - last_activity_at > STALLED_AFTER


def _span(elapsed: timedelta) -> str:
    """ "34 min" in whole minutes; "1 h 12 min" or "1 h" from an hour on."""
    hours, minutes = divmod(int(elapsed.total_seconds()) // 60, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"


def idle_label(idle: timedelta) -> str:
    """ "No activity for 34 min"."""
    return f"No activity for {_span(idle)}"


@dataclass(frozen=True)
class TaskActivity:
    """A task's last activity (None without any timeline entry) and whether
    its working agent looks stuck, for readers that have no card."""

    last_activity_at: datetime | None
    stalled: bool


def no_reply_label(waited: timedelta) -> str:
    """ "No agent reply for 2 h 40 min": a card waiting for an agent (K346)."""
    return f"No agent reply for {_span(waited)}"

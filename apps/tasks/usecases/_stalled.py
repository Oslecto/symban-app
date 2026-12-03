"""Shared by get_board_version and list_task_activity (K70): whether a task
is stalled from what task_gateway.board_layout reads, without building cards."""

from datetime import datetime

from apps.tasks.domain.stalled import is_stalled
from apps.tasks.domain.statuses import AgentStatus


def layout_stalled(working: bool, last_activity_at: datetime | None, now: datetime) -> bool:
    # The layout only says whether some agent works, which is all the rule
    # looks at.
    return is_stalled((AgentStatus.WORKING,) if working else (), last_activity_at, now)

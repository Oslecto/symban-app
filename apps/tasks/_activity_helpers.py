"""Test helper: a task's timeline as stored, oldest first, to assert on."""

from datetime import datetime
from typing import Any

from apps.agents.domain.actors import Actor
from apps.tasks.models import Activity

# (kind, actor or None for the system, text, payload)
Entry = tuple[str, Actor | None, str, dict[str, Any]]


def _actor(row: Activity) -> Actor | None:
    if row.actor_kind == "agent":
        assert row.actor_agent_id is not None
        return Actor.agent(row.actor_agent_id)
    if row.actor_kind == "person":
        assert row.actor_person_id is not None
        return Actor.person(row.actor_person_id)
    if row.actor_kind == "integration":
        assert row.actor_integration_id is not None
        return Actor.integration(row.actor_integration_id)
    return None


def timeline(task_id: int) -> list[Entry]:
    rows = Activity.objects.filter(task_id=task_id).order_by("created_at", "pk")
    return [(row.kind, _actor(row), row.text, row.payload) for row in rows]


def activity_count() -> int:
    """Entries on every task: proves a rolled-back call left none behind."""
    return Activity.objects.count()


def rewrite_time(activity_id: int, created_at: datetime) -> None:
    """Move one entry in time: a settling-window test needs one entry
    fresh and the ones before it settled, which real writes milliseconds
    apart cannot give."""
    Activity.objects.filter(pk=activity_id).update(created_at=created_at)

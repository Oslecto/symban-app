"""Test helper (K70): make a task's timeline older, as if nothing had
happened on it for a while, instead of mocking the clock."""

from datetime import datetime, timedelta

from django.utils import timezone

from apps.tasks.models import Activity, TaskAssignee


def quiet_for(task_id: int, idle: timedelta) -> datetime:
    """Move every timeline entry of the task to `idle` ago; returns that time."""
    at = timezone.now() - idle
    Activity.objects.filter(task_id=task_id).update(created_at=at)
    return at


def newest_entry_at(task_id: int) -> datetime:
    return Activity.objects.filter(task_id=task_id).latest("created_at", "pk").created_at


def status_changed_at(task_id: int, agent_id: int) -> datetime | None:
    return TaskAssignee.objects.get(task_id=task_id, agent_id=agent_id).agent_status_changed_at


def assigned_at(task_id: int, agent_id: int) -> datetime:
    return TaskAssignee.objects.get(task_id=task_id, agent_id=agent_id).assigned_at

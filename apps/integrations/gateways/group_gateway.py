"""IntegrationGroup rows: the task each "Group by" key goes to (K134)."""

from typing import TYPE_CHECKING

from apps.integrations.models import IntegrationGroup

if TYPE_CHECKING:
    from apps.tasks.models import Task


def find_task(integration_id: int, key: str) -> "Task | None":
    """The group's task, with its column, or None when the group has none."""
    group = (
        IntegrationGroup.objects.select_related("task__column")
        .filter(integration_id=integration_id, key=key)
        .first()
    )
    return None if group is None else group.task


def point_group(integration_id: int, key: str, task_id: int) -> None:
    """Make `task_id` the group's task. Called with the integration row
    locked, so no two deliveries race to create the same group."""
    IntegrationGroup.objects.update_or_create(
        integration_id=integration_id, key=key, defaults={"task_id": task_id}
    )

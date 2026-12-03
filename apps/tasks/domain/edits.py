"""Editing a task's title and description (#15): pure rules, shared by the
task modal and the MCP `update_task` tool through the update_task use case."""

from collections.abc import Mapping
from dataclasses import dataclass

from apps.tasks.domain.validators import normalize_task_description, normalize_task_title


@dataclass(frozen=True)
class TaskEdit:
    """Intent to edit a task, as typed. None leaves that field as it is; an
    empty description clears it. Not yet validated."""

    title: str | None = None
    description: str | None = None
    # K257.2: card field values by key, as sent (field_values.field_changes
    # checks them against the board); None leaves every value as it is.
    fields: Mapping[str, object] | None = None


def task_changes(title: str, description: str, edit: TaskEdit) -> dict[str, str]:
    """The edit's fields, normalized, that differ from the task's current
    `title` and `description`: empty when the edit changes nothing.

    Only real changes count, so a replayed edit writes nothing and the
    "edited" activity entry (#9) is recorded once.

    Raises InvalidTaskTitle for a blank or too long title.
    """
    changes: dict[str, str] = {}
    if edit.title is not None:
        new_title = normalize_task_title(edit.title)
        if new_title != title:
            changes["title"] = new_title
    if edit.description is not None:
        new_description = normalize_task_description(edit.description)
        if new_description != description:
            changes["description"] = new_description
    return changes

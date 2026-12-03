"""Shared by the task use cases: a stored timeline row as people and agents
read it (domain/timeline.py)."""

from typing import TYPE_CHECKING

from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.changes import Change, ChangedTask
from apps.tasks.domain.timeline import (
    SYSTEM_AUTHOR,
    ActivityAuthor,
    ActivityEntry,
    agent_author,
    deleted_author,
    integration_author,
    person_author,
)
from apps.tasks.usecases._assignees import person_image
from apps.workspaces.domain.people import build_person

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.agents.models import Agent
    from apps.integrations.models import Integration
    from apps.tasks.models import Activity


def author_of(
    kind: str,
    agent: "Agent | None",
    user: "User | None",
    integration: "Integration | None" = None,
) -> ActivityAuthor:
    """Who acted, from a row's actor kind and its agent, person or
    integration (loaded): the system, that author, or the deleted one of
    that kind."""
    if kind == "system":
        return SYSTEM_AUTHOR
    if integration is not None:
        return integration_author(integration.pk, integration.name)
    if agent is not None:
        return agent_author(agent.pk, agent.name, agent.color, image_id=agent.image_id)
    if user is not None:
        return person_author(
            build_person(user.pk, user.first_name, user.last_name, user.username),
            image_id=person_image(user),
        )
    return deleted_author(kind)


def _author(row: "Activity") -> ActivityAuthor:
    return author_of(row.actor_kind, row.actor_agent, row.actor_person, row.actor_integration)


def activity_entry(row: "Activity") -> ActivityEntry:
    return ActivityEntry(
        id=row.pk,
        kind=ActivityKind(row.kind),
        author=_author(row),
        text=row.text,
        payload=row.payload,
        created_at=row.created_at,
    )


def change(row: "Activity") -> Change:
    """A row of a board's timeline with its task as it is now (K66),
    loaded by activity_gateway.list_after."""
    task = row.task
    return Change(
        entry=activity_entry(row),
        task=ChangedTask(
            id=task.pk,
            key=task.key,
            title=task.title,
            column_id=task.column.pk,
            column_name=task.column.name,
            archived=task.archived_at is not None,
        ),
    )

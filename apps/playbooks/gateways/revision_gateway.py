from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from django.db.models import Max

from apps.agents.domain.actors import Actor
from apps.playbooks.domain.entities import Revision, Subject
from apps.playbooks.domain.exceptions import PlaybookChanged
from apps.playbooks.models import PlaybookRevision
from apps.tasks.domain.timeline import (
    ActivityAuthor,
    agent_author,
    deleted_author,
    person_author,
)
from apps.workspaces.domain.people import build_person

if TYPE_CHECKING:
    from django.db.models import QuerySet


def _rows(subject: Subject) -> "QuerySet[PlaybookRevision]":
    # The workspace is always part of the filter: a role is reached through
    # its workspace too, so another workspace's id finds nothing.
    rows = PlaybookRevision.objects.filter(workspace_id=subject.workspace_id)
    if subject.agent_id is None:
        rows = rows.filter(
            board_id=subject.board_id,
            agent__isnull=True,
            document=subject.document.value,
            # K438.2: one person's own layer, or the board's (no person).
            person_id=subject.person_id,
        )
    else:
        rows = rows.filter(agent_id=subject.agent_id)
    return rows.select_related("actor_person", "actor_agent")


def _author(row: PlaybookRevision) -> ActivityAuthor:
    if row.actor_agent is not None:
        agent = row.actor_agent
        return agent_author(agent.pk, agent.name, agent.color)
    if row.actor_person is not None:
        user = row.actor_person
        return person_author(build_person(user.pk, user.first_name, user.last_name, user.username))
    return deleted_author(row.actor_kind)


def _revision(row: PlaybookRevision) -> Revision:
    return Revision(
        version=row.version,
        content=row.content,
        author=_author(row),
        reverted_from_version=row.reverted_from_version,
        created_at=row.created_at,
    )


def latest(subject: Subject) -> Revision | None:
    row = _rows(subject).order_by("-version").first()
    return None if row is None else _revision(row)


def latest_version(subject: Subject) -> int:
    """0 when the subject has no version yet."""
    newest: int | None = _rows(subject).aggregate(newest=Max("version"))["newest"]
    return newest or 0


def latest_roles(workspace_id: int) -> dict[int, Revision]:
    """The current version of each role of the workspace's agents that has
    one, by agent id: one query for the agents page."""
    rows = (
        PlaybookRevision.objects.filter(workspace_id=workspace_id, agent__isnull=False)
        .select_related("actor_person", "actor_agent")
        .order_by("agent_id", "-version")
        .distinct("agent_id")  # Postgres DISTINCT ON: the newest row per agent
    )
    return {row.agent_id: _revision(row) for row in rows if row.agent_id is not None}


def get(subject: Subject, version: int) -> Revision | None:
    row = _rows(subject).filter(version=version).first()
    return None if row is None else _revision(row)


def list_newest(subject: Subject, limit: int, before_version: int | None = None) -> list[Revision]:
    """Up to `limit` versions, newest first, only those below
    `before_version` when given."""
    rows = _rows(subject)
    if before_version is not None:
        rows = rows.filter(version__lt=before_version)
    return [_revision(row) for row in rows.order_by("-version")[:limit]]


def _actor_fields(actor: Actor) -> dict[str, object]:
    if actor.is_agent:
        return {"actor_kind": "agent", "actor_agent_id": actor.id}
    return {"actor_kind": "person", "actor_person_id": actor.id}


def insert(
    subject: Subject,
    version: int,
    content: str,
    actor: Actor,
    reverted_from_version: int | None = None,
) -> Revision:
    """Write `version`, the one after the version the caller read. When it
    is already taken, someone saved first: PlaybookChanged, nothing saved.
    Call inside the use case's transaction (the savepoint keeps it usable).
    """
    try:
        with transaction.atomic():
            row = PlaybookRevision.objects.create(
                workspace_id=subject.workspace_id,
                board_id=subject.board_id,
                agent_id=subject.agent_id,
                document=subject.document.value,
                person_id=subject.person_id,
                version=version,
                content=content,
                reverted_from_version=reverted_from_version,
                **_actor_fields(actor),
            )
    except IntegrityError as exc:
        current = latest_version(subject)
        if current < version:
            raise  # not the version constraint: a bug, not a conflict
        raise PlaybookChanged(subject.noun, version - 1, current) from exc
    return _revision(row)

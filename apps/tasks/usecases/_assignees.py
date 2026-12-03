"""Shared by the task use cases: an assignee row as the card draws it, and
as the timeline names it."""

from typing import TYPE_CHECKING
from uuid import UUID

from apps.tasks.domain.activity import Payload, named
from apps.tasks.domain.cards import CardAssignee, agent_assignee, person_assignee
from apps.tasks.domain.statuses import AgentStatus, StatusVia, status_via
from apps.workspaces.domain.people import build_person

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.agents.models import WorkspaceToken
    from apps.tasks.models import TaskAssignee


def person_image(user: "User") -> UUID | None:
    """The person's photo (K219.3), read from the membership the gateway
    loaded with the user (select_related, so no query per avatar). A person
    removed from the workspace has no membership: Django raises a
    RelatedObjectDoesNotExist, which is an AttributeError, so None."""
    membership = getattr(user, "membership", None)
    return None if membership is None else membership.image_id


def credential_via(credential: "WorkspaceToken") -> StatusVia | None:
    """Whose connection a credential is (K240): its kind and label, and the
    person loaded with it (select_related created_by)."""
    user = credential.created_by
    person_name = (
        None
        if user is None
        else build_person(user.pk, user.first_name, user.last_name, user.username).display_name
    )
    return status_via(credential.kind, credential.label, person_name)


def assignee_via(row: "TaskAssignee") -> StatusVia | None:
    """Whose connection the agent's current status came through (K240),
    from the credential and its person the gateway loaded with the row."""
    credential = row.agent_status_via
    return None if credential is None else credential_via(credential)


def card_assignee(row: "TaskAssignee") -> CardAssignee:
    if row.agent is not None:
        # Never changed since the assignment: it is the status it got then.
        since = row.agent_status_changed_at or row.assigned_at
        return agent_assignee(
            row.agent.pk,
            row.agent.name,
            row.agent.color,
            AgentStatus(row.agent_status),
            since,
            archived=row.agent.archived_at is not None,
            image_id=row.agent.image_id,
            via=assignee_via(row),
        )
    # The check constraint guarantees a person when there is no agent.
    assert row.person is not None
    user = row.person
    return person_assignee(
        build_person(user.pk, user.first_name, user.last_name, user.username),
        image_id=person_image(user),
    )


def assignee_payload(row: "TaskAssignee") -> Payload:
    """The `assignee` of an "assigned"/"unassigned" timeline entry."""
    assignee = card_assignee(row)
    return {
        "assignee": {"kind": assignee.actor.kind.value, **named(assignee.actor.id, assignee.name)}
    }

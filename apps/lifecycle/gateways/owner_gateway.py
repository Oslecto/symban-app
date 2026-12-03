"""Who may get an activation or reactivation email (K322), read from the
workspaces, the timeline and the analytics milestones. Read only."""

from collections.abc import Iterable
from datetime import datetime

from django.db.models import Exists, OuterRef, Subquery

from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.models import Milestone
from apps.lifecycle.domain.emails import Owner
from apps.lifecycle.models import EmailOptOut
from apps.tasks.models import Activity
from apps.workspaces.domain.entities import Role
from apps.workspaces.models import Membership

# A write on a card counts when a person or an agent made it; an
# integration's delivery or the system's note do not (G19's rule).
_WRITERS = ("person", "agent")


def eligible_owners(
    *,
    joined_since: datetime,
    excluded_workspace_ids: Iterable[int],
    excluded_person_ids: Iterable[int] = (),
    person_id: int | None = None,
) -> list[Owner]:
    """The owners who signed up from `joined_since` on, outside
    `excluded_workspace_ids`, not in `excluded_person_ids` (the team's own
    accounts), active, with an address, neither staff nor
    superuser (whose accounts are made in the admin, not from a link opened
    in their email) and not opted out. Each with what the rule decides on.
    `person_id` narrows it to that person (a job checking one email)."""
    first_agent = Milestone.objects.filter(
        kind=MilestoneKind.WORKSPACE_FIRST_AGENT, subject_id=OuterRef("workspace_id")
    )
    last_write = (
        Activity.objects.filter(
            task__board__workspace_id=OuterRef("workspace_id"), actor_kind__in=_WRITERS
        )
        .order_by("-created_at")
        .values("created_at")[:1]
    )
    memberships = Membership.objects.all()
    if person_id is not None:
        memberships = memberships.filter(user_id=person_id)
    rows = (
        memberships.filter(
            role=Role.OWNER,
            user__date_joined__gte=joined_since,
            user__is_active=True,
            user__is_staff=False,
            user__is_superuser=False,
        )
        .exclude(user__email="")
        .exclude(workspace_id__in=list(excluded_workspace_ids))
        .exclude(user_id__in=list(excluded_person_ids))
        .exclude(user_id__in=EmailOptOut.objects.values("person_id"))
        .annotate(has_agent=Exists(first_agent), last_write_at=Subquery(last_write))
        .order_by("pk")
        .values_list("user_id", "workspace_id", "user__date_joined", "has_agent", "last_write_at")
    )
    return [
        Owner(
            person_id=person_id,
            workspace_id=workspace_id,
            joined_at=joined_at,
            has_agent=has_agent,
            last_write_at=last_write_at,
        )
        for person_id, workspace_id, joined_at, has_agent, last_write_at in rows
    ]

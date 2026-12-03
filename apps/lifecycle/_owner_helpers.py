"""Builders for the lifecycle tests (K322): owners signed up at a given
time, writes on their cards at a given time, connected agents."""

from datetime import datetime, timedelta
from typing import Any

from django.contrib.auth.models import User
from django.utils import timezone

from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.models import Milestone
from apps.boards.factories import ColumnFactory
from apps.tasks.factories import TaskFactory
from apps.tasks.models import Activity
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, UserFactory
from apps.workspaces.models import Workspace


def an_owner(*, joined_ago: timedelta = timedelta(days=2), **user_fields: Any) -> User:
    """A person who signed up `joined_ago` and owns a new workspace. Any:
    values of the User model's fields (is_staff, email...)."""
    fields = {"email": "owner@example.com", **user_fields}
    person = UserFactory.create(date_joined=timezone.now() - joined_ago, **fields)
    MembershipFactory.create(user=person, role=Role.OWNER)
    return person


def workspace_of(person: User) -> Workspace:
    return Workspace.objects.get(memberships__user=person)


def write_on_a_card(
    workspace: Workspace, *, ago: timedelta, actor_kind: str = "person"
) -> datetime:
    """A timeline entry on a card of `workspace`, `ago` in the past, by an
    actor of `actor_kind` (its foreign key left empty, as after a delete)."""
    task = TaskFactory.create(column=ColumnFactory.create(board__workspace=workspace))
    entry = Activity.objects.create(task=task, kind="comment", actor_kind=actor_kind)
    at = timezone.now() - ago
    Activity.objects.filter(pk=entry.pk).update(created_at=at)
    return at


def connect_an_agent(workspace: Workspace) -> None:
    Milestone.objects.create(kind=MilestoneKind.WORKSPACE_FIRST_AGENT, subject_id=workspace.pk)

from datetime import datetime, timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.lifecycle._owner_helpers import an_owner, connect_an_agent, workspace_of, write_on_a_card
from apps.lifecycle.domain.emails import Owner
from apps.lifecycle.gateways import owner_gateway
from apps.lifecycle.models import EmailOptOut
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, UserFactory

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

LONG_AGO = timedelta(days=365)


def owners(
    *,
    joined_since: datetime | None = None,
    excluded: tuple[int, ...] = (),
    person_id: int | None = None,
) -> list[Owner]:
    return owner_gateway.eligible_owners(
        joined_since=joined_since or timezone.now() - LONG_AGO,
        excluded_workspace_ids=excluded,
        person_id=person_id,
    )


def ids(found: list[Owner]) -> list[int]:
    return [owner.person_id for owner in found]


def test_reads_an_owner_with_no_agent_and_no_write() -> None:
    person = an_owner()

    assert owners() == [
        Owner(
            person_id=person.pk,
            workspace_id=workspace_of(person).pk,
            joined_at=person.date_joined,
            has_agent=False,
            last_write_at=None,
        )
    ]


def test_reads_the_first_agent_and_the_newest_person_or_agent_write() -> None:
    person = an_owner()
    workspace = workspace_of(person)
    connect_an_agent(workspace)
    write_on_a_card(workspace, ago=timedelta(days=9))
    newest = write_on_a_card(workspace, ago=timedelta(days=4), actor_kind="agent")
    write_on_a_card(workspace, ago=timedelta(days=1), actor_kind="integration")
    write_on_a_card(workspace, ago=timedelta(hours=1), actor_kind="system")

    [owner] = owners()

    assert (owner.has_agent, owner.last_write_at) == (True, newest)


def test_ignores_writes_on_another_workspace() -> None:
    person = an_owner()
    write_on_a_card(workspace_of(an_owner()), ago=timedelta(days=1))

    found = {owner.person_id: owner for owner in owners()}

    assert found[person.pk].last_write_at is None


def test_leaves_out_who_signed_up_before_the_start() -> None:
    an_owner(joined_ago=timedelta(days=10))
    recent = an_owner(joined_ago=timedelta(days=2))

    assert ids(owners(joined_since=timezone.now() - timedelta(days=5))) == [recent.pk]


def test_leaves_out_the_excluded_workspaces() -> None:
    internal = an_owner()
    other = an_owner()

    found = owners(excluded=(workspace_of(internal).pk,))

    assert ids(found) == [other.pk]


@pytest.mark.parametrize(
    "fields",
    [{"is_staff": True}, {"is_superuser": True}, {"is_active": False}, {"email": ""}],
)
def test_leaves_out_staff_inactive_and_addressless_people(fields: dict[str, Any]) -> None:
    an_owner(**fields)
    kept = an_owner()

    assert ids(owners()) == [kept.pk]


def test_leaves_out_who_opted_out() -> None:
    EmailOptOut.objects.create(person=an_owner())
    kept = an_owner()

    assert ids(owners()) == [kept.pk]


def test_leaves_out_members_who_are_not_owners() -> None:
    owner = an_owner()
    member = UserFactory.create(email="member@example.com", date_joined=timezone.now())
    MembershipFactory.create(user=member, workspace=workspace_of(owner), role=Role.MEMBER)

    assert ids(owners()) == [owner.pk]


def test_reads_one_person_only_when_asked() -> None:
    an_owner()
    asked = an_owner()

    assert ids(owners(person_id=asked.pk)) == [asked.pk]


def test_leaves_out_the_excluded_people() -> None:
    internal = an_owner()
    kept = an_owner()

    found = owner_gateway.eligible_owners(
        joined_since=timezone.now() - LONG_AGO,
        excluded_workspace_ids=(),
        excluded_person_ids=[internal.pk],
    )

    assert ids(found) == [kept.pk]

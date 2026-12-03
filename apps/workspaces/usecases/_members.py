"""How a membership row reads as the domain's Member: one place for the
use cases of the workspace's people (K141)."""

from typing import TYPE_CHECKING

from apps.workspaces.domain.entities import Member, Role
from apps.workspaces.domain.people import build_person

if TYPE_CHECKING:
    from apps.workspaces.models import Membership


def to_member(membership: "Membership") -> Member:
    user = membership.user
    return Member(
        person=build_person(user.pk, user.first_name, user.last_name, user.get_username()),
        email=user.email,
        role=Role(membership.role),
        joined_at=membership.joined_at,
        image_id=membership.image_id,
    )


def owner_ids(memberships: "list[Membership]") -> frozenset[int]:
    return frozenset(m.user_id for m in memberships if m.role == Role.OWNER)

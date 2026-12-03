"""Who manages a workspace's people (K141, option B).

A role is workspace-wide: an owner invites, changes roles and removes
people; a member works on the boards. Per-board access (K142, option C)
is meant to be an addition next to the role (a grant of a board to a
membership), not a change of what the role means, so nothing here names
a board.
"""

from dataclasses import dataclass

from apps.agents.domain.actors import Actor, ActorKind
from apps.workspaces.domain.entities import Member, Role
from apps.workspaces.domain.exceptions import LastOwner, NotAnOwner


def check_can_manage(actor: Actor, owner_ids: frozenset[int]) -> None:
    """Raise NotAnOwner unless the actor is a person who owns the workspace
    (`owner_ids` are user ids). An agent never manages people, whatever
    its id."""
    if actor.kind is not ActorKind.PERSON or actor.id not in owner_ids:
        raise NotAnOwner()


def check_keeps_an_owner(owner_ids: frozenset[int], person_id: int, new_role: Role | None) -> None:
    """Raise LastOwner when giving `person_id` the role `new_role` (None:
    removing them) would leave the workspace without an owner."""
    remaining = owner_ids | {person_id} if new_role is Role.OWNER else owner_ids - {person_id}
    if not remaining:
        raise LastOwner()


@dataclass(frozen=True)
class Roster:
    """The people of a workspace as the Members page reads them."""

    members: tuple[Member, ...]

    @property
    def owners(self) -> tuple[Member, ...]:
        return tuple(m for m in self.members if m.role is Role.OWNER)

    @property
    def sole_owner_id(self) -> int | None:
        """The only owner, whose role and removal are locked; None when
        there are several."""
        owners = self.owners
        return owners[0].person.id if len(owners) == 1 else None

    def is_owner(self, person_id: int) -> bool:
        return any(m.person.id == person_id for m in self.owners)

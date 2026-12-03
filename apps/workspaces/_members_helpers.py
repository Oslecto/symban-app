"""A workspace with people for the K141 tests: an owner, a member, and a
workspace webhook (on) whose manager agent receives what is published."""

from apps.agents.domain.actors import Actor
from apps.dispatches._routing_helpers import Workspace
from apps.workspaces.factories import MembershipFactory, UserFactory


class People(Workspace):
    def __init__(self) -> None:
        super().__init__()
        self.turn(on=True)
        # Workspace() makes a member as `person`; here it owns the workspace.
        self.owner_membership = MembershipFactory.create(
            workspace_id=self.id, user=UserFactory.create(first_name="Olga"), role="owner"
        )
        self.owner = Actor.person(self.owner_membership.user_id)
        self.member_membership = MembershipFactory.create(
            workspace_id=self.id, user=UserFactory.create(first_name="Mia")
        )
        self.member = Actor.person(self.member_membership.user_id)

    def events(self) -> list[tuple[str, dict[str, object]]]:
        """(event, change) of each workspace webhook delivery."""
        return [(r.event, r.payload["change"]) for r in self.rows()]

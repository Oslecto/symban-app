"""A workspace with an Owner, a team "Growth" with its leader and a plain
member, and a Member of the workspace outside the team (K398.3): shared by
the tests of the team use cases and the Teams page."""

from dataclasses import dataclass

from apps.agents.domain.actors import Actor
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    WorkspaceFactory,
)
from apps.workspaces.models import Team, TeamMember


@dataclass(frozen=True)
class Crew:
    workspace_id: int
    team_id: int
    owner: int
    leader: int
    member: int
    outsider: int

    def as_(self, person_id: int) -> Actor:
        return Actor.person(person_id)

    def people(self) -> list[tuple[int, bool]]:
        """(person, is_leader) of the team, by person."""
        rows = TeamMember.objects.filter(team_id=self.team_id).order_by("person_id")
        return list(rows.values_list("person_id", "is_leader"))

    def team(self) -> tuple[str, int] | None:
        """(name, revision) of the team, None once it is gone."""
        return Team.objects.filter(pk=self.team_id).values_list("name", "revision").first()


def crew(workspace_id: int | None = None) -> Crew:
    ws = workspace_id or WorkspaceFactory.create().id
    owner = MembershipFactory.create(workspace_id=ws, role=Role.OWNER).user_id
    leader, member, outsider = (MembershipFactory.create(workspace_id=ws).user_id for _ in range(3))
    team = TeamFactory.create(workspace_id=ws, name="Growth")
    TeamMemberFactory.create(team=team, person_id=leader, is_leader=True)
    TeamMemberFactory.create(team=team, person_id=member)
    return Crew(ws, team.pk, owner, leader, member, outsider)

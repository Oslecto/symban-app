"""A workspace with a board, its creator, an Owner and a Member who is not
on it (K395.6): shared by the tests of the access use cases and pages."""

from dataclasses import dataclass

from apps.agents.domain.actors import Actor
from apps.boards.domain.access import BoardVisibility
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    WorkspaceFactory,
)


@dataclass(frozen=True)
class Team:
    workspace_id: int
    owner: int
    creator: int
    member: int
    board_id: int

    def as_(self, person_id: int) -> Actor:
        return Actor.person(person_id)


def team(visibility: BoardVisibility = BoardVisibility.WORKSPACE) -> Team:
    """The Owner is not on the board; the creator is, as every creator."""
    workspace_id = WorkspaceFactory.create().id
    owner = MembershipFactory.create(workspace_id=workspace_id, role=Role.OWNER).user_id
    creator = MembershipFactory.create(workspace_id=workspace_id, role=Role.MEMBER).user_id
    member = MembershipFactory.create(workspace_id=workspace_id, role=Role.MEMBER).user_id
    board = create_board.execute(
        workspace_id,
        BoardData(name="Plans", visibility=visibility),
        actor=Actor.person(creator),
    )
    return Team(workspace_id, owner, creator, member, board.id)


@dataclass(frozen=True)
class Squad:
    """A team of the workspace (K398.4): its leader and a plain member of
    it, neither on the board."""

    team_id: int
    leader: int
    teammate: int


def squad(t: Team, name: str = "Growth") -> Squad:
    leader = MembershipFactory.create(workspace_id=t.workspace_id, role=Role.MEMBER).user_id
    teammate = MembershipFactory.create(workspace_id=t.workspace_id, role=Role.MEMBER).user_id
    group = TeamFactory.create(workspace_id=t.workspace_id, name=name)
    TeamMemberFactory.create(team=group, person_id=leader, is_leader=True)
    TeamMemberFactory.create(team=group, person_id=teammate)
    return Squad(group.pk, leader, teammate)

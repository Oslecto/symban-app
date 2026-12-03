"""What the team use cases share (K398.3): who may change a team, the
change they publish and the person a change names. Teams are managed on
the Teams page only (ADR-001, Teams; request 464)."""

from typing import TYPE_CHECKING

from apps.agents.domain.actors import Actor, ActorKind
from apps.boards.gateways import live_gateway
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import Payload, Subject
from apps.dispatches.usecases import publish_change
from apps.workspaces.domain.exceptions import OnlyOwnersManageTeams, TeamChangeNotAllowed
from apps.workspaces.domain.people import display_name
from apps.workspaces.domain.teams import can_manage_people
from apps.workspaces.gateways import membership_gateway, person_gateway, team_gateway

if TYPE_CHECKING:
    from apps.workspaces.models import Team


def check_owner(workspace_id: int, actor: Actor) -> None:
    """OnlyOwnersManageTeams unless the actor is a person who owns the
    workspace: creating, renaming and deleting a team. Never an agent."""
    if actor.kind is not ActorKind.PERSON or not membership_gateway.is_owner(
        workspace_id, actor.id
    ):
        raise OnlyOwnersManageTeams()


def lock_people_team(workspace_id: int, team_id: int, actor: Actor) -> "Team":
    """The team, locked until the transaction ends, once the actor is known
    to change its people: a workspace Owner or one of its leaders
    (TeamChangeNotAllowed; never an agent). TeamNotFound first, for a team
    that is not the workspace's."""
    if actor.kind is not ActorKind.PERSON:
        raise TeamChangeNotAllowed()
    team = team_gateway.lock(workspace_id, team_id)
    allowed = can_manage_people(
        is_owner=membership_gateway.is_owner(workspace_id, actor.id),
        is_leader=team_gateway.is_leader(team.pk, actor.id),
    )
    if not allowed:
        raise TeamChangeNotAllowed()
    return team


def publish(
    workspace_id: int, team_id: int, name: str, actor: Actor, revision: int, details: Payload
) -> None:
    """`team.changed` to the workspace webhook, keyed by the team's
    revision (#100: no timeline), and the live signal: who is in a team
    changes who opens its boards, so the open pages read again."""
    publish_change.execute(
        actor,
        DispatchEvent.TEAM_CHANGED,
        workspace_id,
        Subject(kind=SubjectKind.TEAM, id=team_id, name=name),
        revision=revision,
        details=details,
    )
    live_gateway.workspace_changed(workspace_id)


def named(person_id: int) -> dict[str, object]:
    """A person as the change names them: id and display name."""
    user = person_gateway.find_person(person_id)
    name = "" if user is None else display_name(user.first_name, user.last_name, user.username)
    return {"id": person_id, "name": name}

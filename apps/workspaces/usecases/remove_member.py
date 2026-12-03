from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.gateways import workspace_token_gateway
from apps.agents.usecases import revoke_workspace_token
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.exceptions import CannotRemoveYourself, MemberNotFound
from apps.workspaces.domain.roles import check_can_manage, check_keeps_an_owner
from apps.workspaces.gateways import membership_gateway, team_gateway
from apps.workspaces.usecases._members import owner_ids, to_member
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, person_id: int, *, actor: Actor) -> Person:
    """Remove a person from the workspace (K141.1) and return who it was.

    Only an owner may, and never themselves (leaving is not a capability
    yet). The person loses access at once: every page and MCP call looks
    their workspace up again, and their next sign-in makes them a new,
    empty personal workspace. Their tasks, assignments and comments stay.
    The OAuth connections they approved in this workspace are revoked
    (each published as `workspace_token.revoked`), so coming back later
    does not revive them. They leave every team of the workspace (K398.3).
    The removal is published as `member.removed`.

    UI-only (ADR-001, Exceptions). Not repeatable by design: removing
    someone who is no longer a member raises MemberNotFound, and changes
    nothing.

    Raises NotAnOwner (also for an agent), MemberNotFound (also a person of
    another workspace), CannotRemoveYourself or LastOwner.
    """
    with transaction.atomic():
        memberships = membership_gateway.lock_members(workspace_id)
        owners = owner_ids(memberships)
        check_can_manage(actor, owners)
        target = next((m for m in memberships if m.user_id == person_id), None)
        if target is None:
            raise MemberNotFound()
        if person_id == actor.id:
            raise CannotRemoveYourself()
        check_keeps_an_owner(owners, person_id, None)
        member = to_member(target)
        connections = [
            c
            for c in workspace_token_gateway.list_active_connections(workspace_id)
            if c.created_by_id == person_id
        ]
        for connection in connections:
            revoke_workspace_token.execute(workspace_id, connection.pk, actor)
        # Request 464, default 6: leaving the workspace leaves every team.
        team_gateway.remove_from_all(workspace_id, person_id)
        membership_gateway.remove(target.pk)
        publish_change.execute(
            actor,
            DispatchEvent.MEMBER_REMOVED,
            workspace_id,
            Subject(kind=SubjectKind.MEMBER, id=target.pk, name=member.person.display_name),
            revision=target.revision,
            details={
                "person_id": person_id,
                "role": member.role.value,
                "revoked_connections": len(connections),
            },
            hint=McpHint(tool="list_people", arguments={}),
        )
        return member.person

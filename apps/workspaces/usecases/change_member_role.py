from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import McpHint, Subject
from apps.dispatches.usecases import publish_change
from apps.workspaces.domain.entities import Member, Role
from apps.workspaces.domain.exceptions import MemberNotFound
from apps.workspaces.domain.roles import check_can_manage, check_keeps_an_owner
from apps.workspaces.gateways import membership_gateway
from apps.workspaces.usecases._members import owner_ids, to_member
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, person_id: int, role: Role, *, actor: Actor) -> Member:
    """Give a person of the workspace the role `role` (K141.1) and return
    them as they are now.

    Only an owner may; an owner may also step down while another owner
    stays. The workspace always keeps an owner. Mirror state: giving the
    role a person already has changes and publishes nothing, so a repeated
    submit is safe. A change is published as `member.role_changed` to the
    workspace webhook; workspace changes have no timeline yet (#100).

    UI-only (ADR-001, Exceptions): who manages the workspace's people is
    an access decision a person makes.

    Raises NotAnOwner (also for an agent, or a person of another
    workspace), MemberNotFound (also a person of another workspace) or
    LastOwner.
    """
    with transaction.atomic():
        memberships = membership_gateway.lock_members(workspace_id)
        owners = owner_ids(memberships)
        check_can_manage(actor, owners)
        target = next((m for m in memberships if m.user_id == person_id), None)
        if target is None:
            raise MemberNotFound()
        old_role = Role(target.role)
        if old_role is role:
            return to_member(target)
        check_keeps_an_owner(owners, person_id, role)
        revision = membership_gateway.set_role(target.pk, role)
        target.role = role
        member = to_member(target)
        publish_change.execute(
            actor,
            DispatchEvent.MEMBER_ROLE_CHANGED,
            workspace_id,
            Subject(kind=SubjectKind.MEMBER, id=target.pk, name=member.person.display_name),
            revision=revision,
            details={"person_id": person_id, "from": old_role.value, "to": role.value},
            hint=McpHint(tool="list_people", arguments={}),
        )
        return member

from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Exists, F, OuterRef, Q

from apps.workspaces.domain.acceptance import CurrentWorkspace
from apps.workspaces.domain.entities import Role
from apps.workspaces.models import Membership, TeamMember, Workspace


def list_members(workspace_id: int) -> list[Membership]:
    """The workspace's memberships with their users, oldest account first."""
    return list(
        Membership.objects.filter(workspace_id=workspace_id)
        .select_related("user")
        .order_by("user_id")
    )


def lock_members(workspace_id: int) -> list[Membership]:
    """The workspace's memberships with their users, row-locked until the
    transaction ends: changes to who owns a workspace count its owners, so
    two of them run one after the other. Only the membership rows are
    locked, not the users."""
    return list(
        Membership.objects.select_for_update(of=("self",))
        .filter(workspace_id=workspace_id)
        .select_related("user")
        .order_by("user_id")
    )


def set_role(membership_id: int, role: Role) -> int:
    """Store the role and return the membership's new revision (one more
    published change)."""
    Membership.objects.filter(pk=membership_id).update(role=role, revision=F("revision") + 1)
    return Membership.objects.values_list("revision", flat=True).get(pk=membership_id)


def remove(membership_id: int) -> None:
    """Delete the membership; the person, their tasks and comments stay."""
    Membership.objects.filter(pk=membership_id).delete()


def find_workspace_of(user_id: int) -> Workspace | None:
    return Workspace.objects.filter(memberships__user_id=user_id).first()


def role_and_leadership(user_id: int, workspace_id: int | None = None) -> tuple[Role, bool] | None:
    """The person's role in their workspace (a person has one, K141) and
    whether they lead a team of it (K398), or None without a workspace
    (their first request makes it), or not that one when `workspace_id` is
    given. One query, and it creates nothing: the avatar menu asks it on
    every page (K400.2, K400.3)."""
    memberships = Membership.objects.filter(user_id=user_id)
    if workspace_id is not None:
        memberships = memberships.filter(workspace_id=workspace_id)
    leads = TeamMember.objects.filter(
        person_id=user_id, is_leader=True, team__workspace_id=OuterRef("workspace_id")
    )
    row = memberships.annotate(leads=Exists(leads)).values_list("role", "leads").first()
    return None if row is None else (Role(row[0]), row[1])


def create_personal_workspace(user_id: int, name: str) -> Workspace:
    """Create a workspace with the person as its only member.

    If the person already has a workspace (two first requests racing past
    find_workspace_of), the unique Membership.user rejects the insert: the
    savepoint drops the half-made workspace and the winner's one is returned.
    """
    try:
        with transaction.atomic():
            workspace = Workspace.objects.create(name=name)
            # Its only member manages it (K141).
            Membership.objects.create(user_id=user_id, workspace=workspace, role=Role.OWNER)
            return workspace
    except IntegrityError:
        return Workspace.objects.get(memberships__user_id=user_id)


def mentions_seen_until(workspace_id: int, user_id: int) -> int | None:
    """The person's Mentions cursor (K115.5): a timeline id, None before
    the first look or for someone who is not a member."""
    seen: int | None = (
        Membership.objects.filter(workspace_id=workspace_id, user_id=user_id)
        .values_list("mentions_seen_until", flat=True)
        .first()
    )
    return seen


def advance_mentions_seen(workspace_id: int, user_id: int, until: int) -> bool:
    """Move the person's Mentions cursor to `until` only when that is
    forward (compare-and-set): a replay or an older id changes nothing and
    returns False."""
    behind = Q(mentions_seen_until__isnull=True) | Q(mentions_seen_until__lt=until)
    moved = Membership.objects.filter(behind, workspace_id=workspace_id, user_id=user_id).update(
        mentions_seen_until=until
    )
    return moved == 1


def is_member(workspace_id: int, user_id: int) -> bool:
    return Membership.objects.filter(workspace_id=workspace_id, user_id=user_id).exists()


def is_active_member(workspace_id: int, user_id: int) -> bool:
    """A member of the workspace whose account is still active (K107: an
    OAuth connection lasts only while its approver does)."""
    return Membership.objects.filter(
        workspace_id=workspace_id, user_id=user_id, user__is_active=True
    ).exists()


def current_workspace(user_id: int) -> CurrentWorkspace | None:
    """The person's workspace with how many boards and people it has, as
    accepting an invitation weighs it (K141.3); None without one."""
    workspace = find_workspace_of(user_id)
    if workspace is None:
        return None
    return CurrentWorkspace(
        id=workspace.pk,
        name=workspace.name,
        boards=workspace.boards.count(),
        members=workspace.memberships.count(),
    )


def join(user_id: int, workspace_id: int, role: Role) -> None:
    """Make the person a member with `role`. The caller holds the person's
    row lock and made sure they have no membership left."""
    Membership.objects.create(user_id=user_id, workspace_id=workspace_id, role=role)


def delete_workspace(workspace_id: int) -> None:
    """Delete a workspace and everything that hangs on it (its membership,
    tokens, settings). Only for an empty one: the caller checked it has no
    boards and one person."""
    Workspace.objects.filter(pk=workspace_id).delete()


def image_of(user_id: int) -> UUID | None:
    """The person's photo (K219.3); None without one or without a
    workspace. By person: one workspace each for now (#5)."""
    return Membership.objects.filter(user_id=user_id).values_list("image_id", flat=True).first()


def swap_image(workspace_id: int, user_id: int, image_id: UUID | None) -> UUID | None:
    """Set the person's photo in the workspace and return the one it
    replaced. The row is locked until the transaction ends, so two uploads
    at once each get the other's id to delete, never the same one."""
    membership = (
        Membership.objects.select_for_update()
        .filter(workspace_id=workspace_id, user_id=user_id)
        .only("pk", "image_id")
        .get()
    )
    Membership.objects.filter(pk=membership.pk).update(image_id=image_id)
    return membership.image_id


def has_image(workspace_id: int, image_id: UUID) -> bool:
    """Whether a person of the workspace has this photo (K219.3)."""
    return Membership.objects.filter(workspace_id=workspace_id, image_id=image_id).exists()


def notification_preferences(user_id: int) -> tuple[bool, bool] | None:
    """The person's (notify_browser, notify_sound), K232; None without a
    workspace. By person: one workspace each for now (#5)."""
    return (
        Membership.objects.filter(user_id=user_id)
        .values_list("notify_browser", "notify_sound")
        .first()
    )


def set_notification_preferences(
    workspace_id: int, user_id: int, *, browser: bool, sound: bool
) -> None:
    """Mirror the person's choice (K232): saving it again changes nothing."""
    Membership.objects.filter(workspace_id=workspace_id, user_id=user_id).update(
        notify_browser=browser, notify_sound=sound
    )


def workspace_name(workspace_id: int) -> str:
    return Workspace.objects.values_list("name", flat=True).get(pk=workspace_id)


def oldest_owner_id(workspace_id: int) -> int | None:
    """The user id of the owner who joined the workspace first (ties by
    membership id), None when it has no owner."""
    return (
        Membership.objects.filter(workspace_id=workspace_id, role=Role.OWNER)
        .order_by("joined_at", "pk")
        .values_list("user_id", flat=True)
        .first()
    )


def is_owner(workspace_id: int, user_id: int) -> bool:
    """Whether the person is an Owner of that workspace (K141)."""
    return Membership.objects.filter(
        workspace_id=workspace_id, user_id=user_id, role=Role.OWNER
    ).exists()

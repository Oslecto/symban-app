from typing import TYPE_CHECKING

from django.db import transaction

from apps.workspaces.domain.entities import Person
from apps.workspaces.domain.workspaces import personal_workspace_name
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.workspaces.models import Workspace


@user_action("whoami")
def execute(person: Person) -> "Workspace":
    """The workspace of the signed-in person, created on first use.

    Explicit provisioning instead of a post_save signal (CLAUDE.md): people
    are created with `createsuperuser`, and their first request makes their personal
    workspace. Safe to repeat: a person never ends up with two.

    `person` is also the actor. The workspace has no task timeline to write
    to; an audit entry for the creation is #100.
    """
    workspace = membership_gateway.find_workspace_of(person.id)
    if workspace is not None:
        return workspace
    with transaction.atomic():
        return membership_gateway.create_personal_workspace(
            person.id, personal_workspace_name(person.display_name)
        )

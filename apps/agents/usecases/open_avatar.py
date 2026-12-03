from typing import IO
from uuid import UUID

from apps.agents.domain.exceptions import AvatarNotFound
from apps.agents.gateways import agent_gateway, avatar_storage_gateway
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


# The image belongs to an agent that `list_agents` returns, or to a person
# of `list_people`; an agent reads it at the same URL with its token
# (open_avatar_with_token).
@user_action("list_agents")
def execute(workspace_id: int, image_id: UUID) -> IO[bytes]:
    """A profile image of the caller's workspace (K219): an agent's, or a
    person's photo (K219.3). Open for reading; the caller closes it.
    Read-only, so it takes no actor.

    Raises AvatarNotFound (unknown, replaced or another workspace's: one
    answer, so ids cannot be probed) or AvatarsNotConfigured.
    """
    if not (
        agent_gateway.has_image(workspace_id, image_id)
        or membership_gateway.has_image(workspace_id, image_id)
    ):
        raise AvatarNotFound()
    return avatar_storage_gateway.open_file(image_id)

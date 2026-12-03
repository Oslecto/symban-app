from typing import IO
from uuid import UUID

from apps.agents.usecases import authenticate_token, open_avatar
from core.user_action import user_action


@user_action("list_agents")
def execute(raw_token: str, image_id: UUID) -> IO[bytes]:
    """A profile image for whoever holds an MCP token (agent or workspace)
    of its workspace: how an agent downloads an image URL in one request,
    as with attachments (K85.2).

    Raises InvalidToken, AvatarNotFound (also another workspace's) or
    AvatarsNotConfigured.
    """
    auth = authenticate_token.execute(raw_token)
    return open_avatar.execute(auth.workspace_id, image_id)
